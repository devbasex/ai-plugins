import pg from "pg";
import { defineConfig } from "vite";

// 接続先は環境定義の env（PGHOST など）から読む
const db = new pg.Pool();

// 開くたびに DB へ書いて数える。止めて起動し直しても数が続けば、データが残っている
async function countVisit(_request, response) {
  await db.query("create table if not exists visits (at timestamptz default now())");
  await db.query("insert into visits default values");
  const { rows } = await db.query("select count(*)::int as visits from visits");
  response.setHeader("content-type", "application/json");
  response.end(JSON.stringify(rows[0]));
}

export default defineConfig({
  server: {
    // 127.0.0.1 だけの待ち受けは、コンテナの外から届かない
    host: "0.0.0.0",
    port: 3000,
    strictPort: true,
    // 同じ PC（<名前>.localhost）と、ほかの端末（<PC>.<tailnet>.ts.net）から開く名前を許す
    allowedHosts: [".localhost", ".ts.net"],
  },
  plugins: [{ name: "visits", configureServer: (server) => void server.middlewares.use("/api/visits", countVisit) }],
});
