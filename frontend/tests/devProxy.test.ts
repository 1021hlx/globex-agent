import { afterEach, expect, it, vi } from "vitest";
import { resolveConfig } from "vite";

afterEach(() => vi.unstubAllEnvs());

it.each([
  ["development", 5283, "http://127.0.0.1:8200"],
  ["demo", 5173, "http://127.0.0.1:8000"],
] as const)("routes %s health and commerce to the same backend", async (mode, port, target) => {
  vi.stubEnv("API_PROXY_TARGET", undefined);
  const { server } = await resolveConfig({ mode }, "serve");
  expect(server.port).toBe(port);
  expect(server.proxy?.["/health"]).toMatchObject({ target });
  expect(server.proxy?.["/commerce"]).toMatchObject({ target, ws: true });
});
