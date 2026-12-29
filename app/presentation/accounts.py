"""浏览器同源登录。账号只由服务端分配，教学用户不自动迁入。"""
import asyncio

from fastapi import HTTPException, Request, Response

from app.infrastructure.local_accounts import COOKIE, SESSION_TTL, LoginLimited
from app.presentation.identity import identity_policy


def register_account_routes(api):
    # 限制并行口令派生的内存占用。
    workers = asyncio.Semaphore(2)

    def status(request, response, account):
        response.headers["Cache-Control"] = "no-store"
        return {"enabled": getattr(api.state, "accounts", None) is not None,
                "required": identity_policy(request).mode == "local", "account": account}

    def writable(request):
        if request.headers.get("x-globex-account") != "1":
            raise HTTPException(403, "请通过账号页面操作")
        store = getattr(api.state, "accounts", None)
        if store is None:
            raise HTTPException(404, "账号服务未启用")
        return store

    @api.get("/commerce/account/session")
    async def session(request: Request, response: Response):
        store = getattr(api.state, "accounts", None)
        account = await asyncio.to_thread(store.lookup, request.cookies.get(COOKIE)) if store else None
        if store and not account and COOKIE in request.cookies:
            response.delete_cookie(COOKIE, path="/commerce", httponly=True, samesite="strict")
        return status(request, response, account)

    @api.post("/commerce/account/logout")
    async def logout(request: Request, response: Response):
        store = writable(request)
        await asyncio.to_thread(store.revoke, request.cookies.get(COOKIE, ""))
        response.delete_cookie(COOKIE, path="/commerce", httponly=True, samesite="strict")
        return status(request, response, None)

    @api.post("/commerce/account/{action}")
    async def authenticate(action: str, request: Request, response: Response):
        store = writable(request)
        if action not in ("login", "register"):
            raise HTTPException(404, "未知账号操作")
        try:
            data = await request.json()
            if not isinstance(data, dict) or set(data) != {"username", "password"} or not all(
                    isinstance(value, str) for value in data.values()):
                raise ValueError()
        except (ValueError, UnicodeError):
            raise HTTPException(400, "请填写用户名和密码") from None
        try:
            async with workers:
                token, account = await asyncio.to_thread(
                    store.authenticate, data["username"], data["password"],
                    request.client.host if request.client else "local",
                    create=action == "register", previous=request.cookies.get(COOKIE, ""))
        except LoginLimited as error:
            raise HTTPException(429, str(error)) from None
        except ValueError as error:
            raise HTTPException(400, str(error)) from None
        response.set_cookie(COOKIE, token, max_age=SESSION_TTL, path="/commerce",
                            secure=request.url.scheme == "https", httponly=True, samesite="strict")
        return status(request, response, account)
