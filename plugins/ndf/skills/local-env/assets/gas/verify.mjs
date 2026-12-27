#!/usr/bin/env node
// GAS の検証用のスプレッドシートとスクリプトを、本番とは別に作って載せる（clasp 3 系）。GAS のリポジトリの根で打つ。
//
//   node verify.mjs create "<題>"   検証用の空のスプレッドシートとスクリプトを作り、.clasp.verify.json に書く
//   node verify.mjs push            検証用のスクリプトへコードを載せる（本番と同じ scriptId なら載せずに止まる）
import { spawnSync } from "node:child_process";
import { existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const PRODUCTION = ".clasp.json";
const VERIFY = ".clasp.verify.json";

function read(path) {
  return existsSync(path) ? JSON.parse(readFileSync(path, "utf8")) : {};
}

function clasp(args, cwd = ".") {
  const done = spawnSync("clasp", args, { cwd, stdio: "inherit" });
  if (done.error) throw new Error(`clasp を起動できない: ${done.error.message}`);
  if (done.status !== 0) throw new Error("clasp が失敗した。上の出力を読む");
}

function create(title) {
  if (!title) throw new Error('題を渡す: node verify.mjs create "<アプリの名前> 検証用"');
  if (existsSync(VERIFY)) throw new Error(`${VERIFY} がもうある。作り直すなら、先に Google ドライブで検証用のスプレッドシートを消し、このファイルを消す`);
  // clasp は親のフォルダの .clasp.json も探し、あれば作らない。本番の設定に触れないよう、空のフォルダで作る
  const empty = mkdtempSync(join(tmpdir(), "gas-verify-"));
  try {
    clasp(["create-script", "--type", "sheets", "--title", title], empty);
    const { scriptId, parentId } = read(join(empty, PRODUCTION));
    // コードのフォルダなどは本番と同じにし、本番を指す値（スクリプト・親のファイル・GCP のプロジェクト）だけを替える
    const { projectId, ...shared } = read(PRODUCTION);
    writeFileSync(VERIFY, `${JSON.stringify({ ...shared, scriptId, parentId }, null, 2)}\n`);
    console.log(`${VERIFY} に書いた`);
  } finally {
    rmSync(empty, { recursive: true, force: true });
  }
}

function push() {
  const { scriptId, parentId } = read(VERIFY);
  if (!scriptId) throw new Error(`${VERIFY} が無い。先に create を打つ`);
  if (scriptId === read(PRODUCTION).scriptId) throw new Error(`${VERIFY} の scriptId が本番と同じなので、載せずに止めた`);
  clasp(["--project", VERIFY, "push", "--force"]);
  console.log(`開く: https://drive.google.com/open?id=${[parentId].flat()[0]}`);
}

const [operation, title] = process.argv.slice(2);
try {
  if (operation === "create") create(title);
  else if (operation === "push") push();
  else throw new Error("使い方: node verify.mjs create <題> | push");
} catch (error) {
  console.error(error.message);
  process.exitCode = 1;
}
