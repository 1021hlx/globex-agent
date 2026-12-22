import { createHash } from "node:crypto";
import { realpathSync } from "node:fs";
import { lstat, readFile, readdir, realpath } from "node:fs/promises";
import { join, resolve } from "node:path";
import type { Plugin } from "vite";
import { maxReportBytes, orderRuns, parseTrace, readHeader, readReport, type ReadEvidence, type RunHeader } from "./src/lib/evaluation";

// 只在教学开发服务器上挂载。目录由服务端发现，浏览器没有按路径读取文件的接口。
export function evaluationPlugin(): Plugin {
  return {
    name: "globex-local-evaluations",
    apply: "serve",
    configureServer(server) {
      const local = evaluationIndex(resolve(realpathSync.native(server.config.root), "../eval/verification"));
      server.middlewares.use("/__evaluations", async (req, res) => {
        const { host, origin } = req.headers;
        const allowed = ["127.0.0.1", "::1", "::ffff:127.0.0.1"].includes(req.socket.remoteAddress ?? "")
          && /^(127\.0\.0\.1|localhost|\[::1\])(:\d+)?$/.test(host ?? "")
          && (!origin || origin === "http://" + host || origin === "https://" + host)
          && (!req.headers["sec-fetch-site"] || req.headers["sec-fetch-site"] === "same-origin");
        res.setHeader("Cache-Control", "no-store");
        if (!allowed || req.method !== "GET" || req.headers["x-globex-eval"] !== "read") {
          res.statusCode = 403;
          res.end();
          return;
        }
        try {
          const params = new URL(req.url ?? "/", "http://localhost").searchParams;
          const key = params.get("run"), row = params.get("case");
          const result = key ? await local.load(key, row) : await local.list();
          res.setHeader("Content-Type", "application/json; charset=utf-8");
          res.end(JSON.stringify(result));
        } catch {
          res.statusCode = 404;
          res.end();
        }
      });
    },
  };
}

export function evaluationIndex(root: string) {
  let directories = new Map<string, string>();
  const reader = (dir: string): ReadEvidence => async name => {
    if (!/^(manifest|results|summary|active)\.json$|^traces\/[a-zA-Z0-9_-]+\.jsonl$/.test(name)) throw Error();
    const file = join(dir, name);
    const stat = await lstat(file).catch(error => {
      if (error.code !== "ENOENT") throw error;
      return null;
    });
    if (!stat) return null;
    if (!stat.isFile() || stat.nlink !== 1 || stat.size > maxReportBytes || await realpath(file) !== file) throw Error();
    return readFile(file, "utf8");
  };
  return {
    async list() {
      const found = new Map<string, string>(), runs: RunHeader[] = [];
      async function scan(dir: string, depth: number) {
        if (depth > 5 || await realpath(dir) !== dir) return;
        const entries = await readdir(dir, { withFileTypes: true });
        if (entries.some(e => e.name === "manifest.json" && e.isFile())) {
          const key = createHash("sha256").update(dir).digest("hex");
          try {
            const item = readHeader(key, JSON.parse(await reader(dir)("manifest.json") ?? "null"));
            if (item) {
              found.set(key, dir);
              runs.push(item);
              return;
            }
          } catch { /* 不完整清单不阻塞其他运行，刷新时重新发现。 */ }
        }
        for (const entry of entries) {
          if (entry.isDirectory() && !["runtime", "isolated", "traces", "rows"].includes(entry.name))
            await scan(join(dir, entry.name), depth + 1);
        }
      }
      try { await scan(root, 0); }
      catch (error) { if ((error as NodeJS.ErrnoException).code !== "ENOENT") throw error; }
      directories = found;
      return orderRuns(runs);
    },
    async load(key: string, selected: string | null) {
      const dir = directories.get(key);
      if (!dir) throw Error();
      const read = reader(dir);
      const run = await readReport(key, read);
      if (selected === null) return run;
      const row = run.rows.find(r => r.key === selected);
      if (!row?.trace) throw Error();
      const text = await read(row.trace);
      if (!text) throw Error();
      return parseTrace(text, row);
    },
  };
}
