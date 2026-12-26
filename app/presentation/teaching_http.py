"""教学站点的只读请求降噪。业务请求仍走原有 ASGI 追踪。"""
from time import time_ns
from uuid import uuid4

from opentelemetry import trace
from opentelemetry.trace import SpanKind, Status, StatusCode

from app.infrastructure.tracing import TracingASGIMiddleware, correlate

QUIET_READS = frozenset({
    "/health", "/commerce/speech/capabilities", "/commerce/image-search/status",
    "/commerce/product-media", "/commerce/shopping-forms", "/commerce/models",
    "/commerce/context", "/commerce/confirmations", "/commerce/skills",
    "/commerce/ag-ui/sessions", "/commerce/automations/session-origins",
    "/commerce/favorites", "/commerce/evaluation-traces",
    "/commerce/evaluation-quality/searches", "/commerce/evaluation-quality/cases",
    "/commerce/evaluation-quality/diagnostics",
})


class TeachingHTTPTracing(TracingASGIMiddleware):
    async def __call__(self, scope, receive, send):
        path = scope.get("path")
        # 工作台自己的审核与同步不向被观测的项目追加 Trace。
        if scope["type"] == "http" and scope["method"] == "POST" and path in {
            "/commerce/evaluation-traces", "/commerce/evaluation-quality/review",
            "/commerce/evaluation-quality/proposal",
        }:
            return await self.app(scope, receive, send)
        if path == "/commerce/ag-ui/run" and scope["type"] == "http" and scope["method"] == "POST":
            from app.application.usecases.catalog_search import search_observer
            from app.infrastructure.search_evidence import record_search
            token = search_observer.set(record_search)
            try:
                return await super().__call__(scope, receive, send)
            finally:
                search_observer.reset(token)
        if scope["type"] != "http" or scope["method"] != "GET" or path not in QUIET_READS:
            return await super().__call__(scope, receive, send)

        # 这些查询不调用模型。保留请求号，在确定失败后才创建包含实际开始时间的错误节点。
        started = time_ns()
        request_id = uuid4().hex
        failure = None

        def start_failure(status):
            span = trace.get_tracer(__name__).start_span(
                f"GET {path}", start_time=started, kind=SpanKind.SERVER,
                attributes={"http.request.method": "GET", "http.route": path,
                            "http.response.status_code": status})
            span.set_status(Status(StatusCode.ERROR))
            return span

        async def send_response(message):
            nonlocal failure
            if message["type"] == "http.response.start":
                headers = [(k, v) for k, v in message.get("headers", [])
                           if k.lower() not in (b"x-request-id", b"x-trace-id")]
                headers.append((b"x-request-id", request_id.encode()))
                if message["status"] >= 400:
                    failure = start_failure(message["status"])
                    ctx = failure.get_span_context()
                    if ctx.is_valid:
                        headers.append((b"x-trace-id", f"{ctx.trace_id:032x}".encode()))
                message = {**message, "headers": headers}
            await send(message)

        with correlate(request_id=request_id):
            try:
                await self.app(scope, receive, send_response)
            except BaseException as exc:
                failure = failure or start_failure(500)
                failure.set_attribute("error.type", type(exc).__name__)
                raise
            finally:
                if failure is not None:
                    failure.end()
