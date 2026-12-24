// 保持教学启动器及 Vite 只监听回环，两个容器共享网络，宿主仅发布本机端口。
import { createServer as tcp, connect } from "node:net";
import { createServer } from "vite";

const vite = await createServer();
await vite.listen();
for (const port of [5283, 8200]) {
  tcp(client => {
    const upstream = connect(port, "127.0.0.1");
    client.on("error", () => upstream.destroy());
    upstream.on("error", () => client.destroy());
    client.pipe(upstream).pipe(client);
  }).listen(port + 10000, "0.0.0.0");
}
