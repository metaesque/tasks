import path from "node:path";
import { fileURLToPath } from "node:url";

const REPORTER_FILE = fileURLToPath(import.meta.url);
export const PROJECTS_ROOT = path.resolve(path.dirname(REPORTER_FILE), "..", "..");

const METHOD_COL_WIDTH = 55;
const US_COL_WIDTH = 7;
const MAX_DISPLAY_US = 9999999;
const STATUS_COL_WIDTH = 10;
export const DIVIDER_RULE = "-".repeat(80);

export const MAX_DIAGNOSTIC_LINE_CHARS = 600;
export const TRUNCATE_HEAD_CHARS = 360;
export const TRUNCATE_TAIL_CHARS = 160;
export const MAX_ERROR_BLOCK_BYTES = 6000;
const MAX_BLOCK_CANDIDATES = 180;
const TB_FRAME_RE =
  /^\s*(?:[A-Za-z]\|\s*)?(?:File "[^"]+", line \d+|at\s+\S)|(?:^|[\s(])(?:file:\/\/)?[A-Za-z0-9_./%-]+\.(?:py|m?js|cjs|ts|tsx|jsx):\d+/;
const EXC_ANCHOR_RE =
  /^\s*(?:Traceback \(most recent call last\):|\[CalledProcessError (?:stderr|stdout)\]|[A-Za-z_][A-Za-z0-9_.]*(?:Error|Exception|Exit|Failure)\b)/;
const JS_EXT_RE = /\.(?:c|m)?js$/i;
const WMC_PREFIX_RE = /^(?:tests\.javascript\.)?mxy\.[A-Za-z0-9_-]+\./;
const TEST_METHOD_PREFIX_RE = /^test_(?=[A-Za-z0-9_])/;
const TRUTHY_VERBOSE_RE = /^(?:1|true|yes|on)$/i;

function stripFileUrl(rawFile = "") {
  const text = String(rawFile || "").trim();
  if (!text.startsWith("file://")) return text;
  try {
    return fileURLToPath(text);
  } catch (_) {
    return text.replace(/^file:\/\//, "");
  }
}

function normalizeClassSegment(rawStem = "") {
  const clean = String(rawStem || "").trim().replace(WMC_PREFIX_RE, "");
  if (!clean) return "NodeSuite";
  const stripped = clean.replace(/^Test(?=[A-Z0-9_])/, "").replace(/^_+/, "");
  return stripped || clean;
}

function normalizeMethodSegment(rawName = "", className = "") {
  let text = String(rawName || "").trim().replace(WMC_PREFIX_RE, "");
  if (!text) return "case";
  for (const pref of [`Test${className}.`, `${className}.`, `Test${className} `, `${className} `]) {
    if (text.startsWith(pref) && text.length > pref.length) {
      text = text.slice(pref.length).trim();
      break;
    }
  }
  const stripped = text.replace(TEST_METHOD_PREFIX_RE, "");
  return stripped || text;
}

function isFileWrapperName(rawName = "", rawFile = "") {
  const nameClean = stripFileUrl(rawName).replace(/\\/g, "/");
  if (!nameClean) return false;
  const fileClean = stripFileUrl(rawFile).replace(/\\/g, "/");
  if (fileClean && (nameClean === fileClean || fileClean.endsWith(`/${nameClean}`))) {
    return true;
  }
  return JS_EXT_RE.test(nameClean) && !nameClean.includes(" ");
}

function classKeyFromEvent(data = {}) {
  const fileClean = stripFileUrl(data?.file || "").replace(/\\/g, "/");
  if (fileClean) {
    const stem = path.posix.basename(fileClean).replace(JS_EXT_RE, "");
    if (stem) return normalizeClassSegment(stem);
  }
  const nameClean = stripFileUrl(data?.name || "").replace(/\\/g, "/");
  if (nameClean && JS_EXT_RE.test(nameClean) && !nameClean.includes(" ")) {
    const stem = path.posix.basename(nameClean).replace(JS_EXT_RE, "");
    if (stem) return normalizeClassSegment(stem);
  }
  return "__global__";
}

/** Middle-elides label to maxChars using a three-dot center splice. */
export function middleElideLabel(label = "", maxChars = METHOD_COL_WIDTH) {
  const text = String(label || "");
  const cap = Math.max(8, Number(maxChars) || METHOD_COL_WIDTH);
  if (text.length <= cap) return text;
  const keep = cap - 3;
  const headLen = Math.ceil(keep / 2);
  const tailLen = Math.floor(keep / 2);
  return `${text.slice(0, headLen)}...${text.slice(text.length - tailLen)}`;
}

/** Splits a Node test target into normalized className, methodName, and fullLabel. */
export function splitNodeTestLabel(rawFile = "", suiteNames = [], rawName = "") {
  const filePath = stripFileUrl(rawFile).replace(/\\/g, "/");
  const baseName = filePath ? path.posix.basename(filePath).replace(JS_EXT_RE, "") : "";
  const className = normalizeClassSegment(baseName || suiteNames[0] || "NodeSuite");

  if (isFileWrapperName(rawName, rawFile)) {
    return { className, methodName: "module_load", fullLabel: `${className}.module_load` };
  }

  const filteredSuites = [];
  for (const sName of suiteNames) {
    if (!sName || isFileWrapperName(sName, rawFile)) continue;
    const normSuite = normalizeClassSegment(sName);
    if (normSuite === className || sName === `Test${className}`) continue;
    filteredSuites.push(normalizeMethodSegment(sName, className));
  }

  const leaf = normalizeMethodSegment(rawName, className);
  const methodName = filteredSuites.length > 0 ? `${filteredSuites.join(".")}.${leaf}` : leaf;
  return { className, methodName, fullLabel: `${className}.${methodName}` };
}

/** Formats a normalized ClassName.method_name label from Node test file, suites, and leaf name. */
export function formatNodeTestLabel(rawFile = "", suiteNames = [], rawName = "") {
  return splitNodeTestLabel(rawFile, suiteNames, rawName).fullLabel;
}

function normalizeStatusField(status = ".", note = "") {
  const raw = String(status || ".").trim() || ".";
  const extra = String(note || "").trim();
  const upper = raw.toUpperCase();
  let lead = "E";
  let tailNote = extra;
  if (upper === "FAIL" || upper === "F") {
    lead = "F";
  } else if (upper === "ERROR" || upper === "E") {
    lead = "E";
  } else if (upper === "SKIP" || upper === "S") {
    lead = "s";
  } else if (upper === "PASS" || raw === ".") {
    lead = ".";
  } else if (".FEs".includes(raw[0])) {
    lead = raw[0];
    const rem = raw.slice(1).trim();
    tailNote = rem && extra ? `${rem} ${extra}` : rem || extra;
  }
  const combined = tailNote ? `${lead} ${tailNote}` : lead;
  return combined.slice(0, STATUS_COL_WIDTH).trimEnd();
}

/** Formats a Column-69 method status row with 55-char method and 7-digit microseconds. */
export function formatTestRow(label = "", durationUs = 0, status = ".", elideLabel = true, note = "") {
  void elideLabel;
  const rawName = String(label || "case").trim() || "case";
  const cleanMeth = rawName.replace(TEST_METHOD_PREFIX_RE, "") || rawName;
  const methCol = middleElideLabel(cleanMeth, METHOD_COL_WIDTH).padEnd(METHOD_COL_WIDTH, " ");
  const usClamped = Math.min(MAX_DISPLAY_US, Math.max(0, Math.round(Number(durationUs) || 0)));
  const usCol = String(usClamped).padStart(US_COL_WIDTH, " ");
  const statusCol = normalizeStatusField(status, note);
  return `  ${methCol} ... ${usCol} ${statusCol}`;
}

function formatDurationUs(durationUs = 0) {
  const us = Math.max(0, Math.round(Number(durationUs) || 0));
  if (us < 1000) return `${us}us`;
  if (us < 1000000) return `${(us / 1000).toFixed(1)}ms`;
  return `${(us / 1000000).toFixed(2)}s`;
}

/** Formats a single <= 80-col concise per-class summary line matching Python. */
export function formatConciseClassLine(
  className = "NodeSuite",
  passed = 0,
  total = 0,
  failed = 0,
  skipped = 0,
  durationUs = 0
) {
  const normCls = normalizeClassSegment(className);
  const pCnt = Math.max(0, Math.round(Number(passed) || 0));
  const fCnt = Math.max(0, Math.round(Number(failed) || 0));
  const sCnt = Math.max(0, Math.round(Number(skipped) || 0));
  const tCnt = Math.max(pCnt + fCnt + sCnt, Math.round(Number(total) || 0));
  const status = fCnt > 0 ? "F" : sCnt > 0 ? "s" : ".";
  const parts = [`${pCnt}/${tCnt} pass`];
  if (fCnt > 0) parts.push(`${fCnt}F`);
  if (sCnt > 0) parts.push(`${sCnt}s`);
  let countsStr = parts.join(" ");
  if (countsStr.length > 17) {
    const compact = [`${pCnt}/${tCnt}p`];
    if (fCnt > 0) compact.push(`${fCnt}F`);
    if (sCnt > 0) compact.push(`${sCnt}s`);
    countsStr = compact.join(" ").slice(0, 17);
  }
  const clsCol = middleElideLabel(normCls, 48).padEnd(48, " ");
  const durCol = formatDurationUs(durationUs).padStart(7, " ");
  return `${clsCol} ... ${countsStr.padStart(17, " ")} ${durCol} ${status}`.slice(0, 80);
}

function splitCleanLines(rawChunk = "") {
  const norm = String(rawChunk || "").replace(/\r\n/g, "\n").replace(/\r/g, "\n");
  if (!norm) return [];
  const parts = norm.split("\n");
  if (parts.length > 0 && parts[parts.length - 1] === "") {
    parts.pop();
  }
  return parts;
}

function hasStackLocation(lines = []) {
  return lines.some(
    (ln) =>
      /\bat\s+/.test(ln) ||
      /(?:file:\/\/|\/|[A-Za-z0-9_.-]+\.(?:c|m)?js):\d+/.test(ln)
  );
}

function formatErrorObjectText(errObj) {
  const name = String(errObj?.name || "Error").trim() || "Error";
  const msg = typeof errObj?.message === "string" ? errObj.message.trim() : "";
  const stack = typeof errObj?.stack === "string" ? errObj.stack.trim() : "";
  if (stack && msg && !stack.includes(msg)) {
    const prefix = msg.startsWith(`${name}:`) ? msg : `${name}: ${msg}`;
    return `${prefix}\n${stack}`;
  }
  if (stack) return stack;
  if (msg) return msg.startsWith(`${name}:`) ? msg : `${name}: ${msg}`;
  return "";
}

/** Extracts clean error and V8 stack lines from a node:test failure event and stderr buffer. */
export function extractNodeFailureLines(data = {}, stderrLines = []) {
  const details = data?.details || {};
  const err = details.error;
  const cause =
    err && typeof err === "object" && "cause" in err && err.cause !== undefined
      ? err.cause
      : null;
  const out = [];

  if (cause && typeof cause === "object") {
    const rawStack = formatErrorObjectText(cause);
    if (rawStack) out.push(...splitCleanLines(rawStack));
  } else if (cause !== null) {
    out.push(String(cause));
  }

  if (out.length === 0 && err) {
    if (typeof err === "object") {
      const errText = formatErrorObjectText(err);
      if (errText) out.push(...splitCleanLines(errText));
    } else {
      out.push(String(err));
    }
  }

  if (
    stderrLines.length > 0 &&
    (!hasStackLocation(out) || err?.failureType === "testCodeFailure")
  ) {
    if (
      err?.failureType === "testCodeFailure" &&
      out.length === 1 &&
      (out[0] === "test failed" || out[0] === "Error: test failed")
    ) {
      out.length = 0;
    }
    out.push(...stderrLines);
  }

  const filePath = stripFileUrl(data?.file || "");
  if (filePath && !hasStackLocation(out)) {
    const lineNo = Number(data?.line) > 0 ? Number(data.line) : 1;
    const colNo = Number(data?.column) > 0 ? Number(data.column) : 1;
    out.push(`    at test_case (${filePath}:${lineNo}:${colNo})`);
  }

  if (out.length === 0) {
    out.push("Test failed without error message.");
  }
  return out;
}

/** Middle-truncates any diagnostic line exceeding 600 characters (360 head + 160 tail). */
export function truncateDiagnosticLine(rawLine = "") {
  const text = String(rawLine ?? "");
  if (text.length <= MAX_DIAGNOSTIC_LINE_CHARS) return text;
  const chars = Array.from(text);
  if (chars.length <= MAX_DIAGNOSTIC_LINE_CHARS) return text;
  const omitted = chars.length - (TRUNCATE_HEAD_CHARS + TRUNCATE_TAIL_CHARS);
  const head = chars.slice(0, TRUNCATE_HEAD_CHARS).join("");
  const tail = chars.slice(chars.length - TRUNCATE_TAIL_CHARS).join("");
  return `${head} ... [TRUNCATED ${omitted} CHARS] ... ${tail}`;
}

function prioritizeBlockIndices(lines = []) {
  const total = lines.length;
  if (total === 0) return [];
  let failIdx = 0;
  for (let i = 0; i < total; i += 1) {
    if (lines[i].startsWith("FAIL: ") || lines[i].startsWith("ERROR: ")) {
      failIdx = i;
      break;
    }
  }
  const frameIdxs = [];
  const excIdxs = [];
  for (let i = failIdx; i < total; i += 1) {
    if (TB_FRAME_RE.test(lines[i])) frameIdxs.push(i);
    else if (EXC_ANCHOR_RE.test(lines[i])) excIdxs.push(i);
  }
  let lastNonEmpty = total - 1;
  for (let i = total - 1; i >= 0; i -= 1) {
    if (lines[i].trim()) {
      lastNonEmpty = i;
      break;
    }
  }
  const ordered = [];
  const seen = new Set();
  const push = (idx) => {
    if (idx >= 0 && idx < total && !seen.has(idx)) {
      seen.add(idx);
      ordered.push(idx);
    }
  };
  push(failIdx);
  if (failIdx + 1 < total) push(failIdx + 1);
  if (frameIdxs.length > 0 && frameIdxs[0] - 1 > failIdx) {
    push(frameIdxs[0] - 1);
  }
  if (frameIdxs.length <= 24) {
    for (let i = frameIdxs.length - 1; i >= 0; i -= 1) push(frameIdxs[i]);
  } else {
    for (let i = frameIdxs.length - 1; i >= frameIdxs.length - 16; i -= 1) push(frameIdxs[i]);
    for (let i = 0; i < 8; i += 1) push(frameIdxs[i]);
  }
  push(lastNonEmpty);
  for (let i = excIdxs.length - 1; i >= 0; i -= 1) push(excIdxs[i]);
  for (let i = total - 1; i > Math.max(failIdx, total - 61); i -= 1) push(i);
  for (let i = failIdx + 1; i < Math.min(total, failIdx + 31); i += 1) push(i);
  for (let i = failIdx - 1; i > Math.max(-1, failIdx - 31); i -= 1) push(i);
  for (let i = 0; i < Math.min(failIdx, 10); i += 1) push(i);
  return ordered.slice(0, MAX_BLOCK_CANDIDATES);
}

function renderSelectedLines(lines = [], selectedSet = new Set()) {
  if (selectedSet.size === 0) return "";
  const sorted = Array.from(selectedSet).sort((a, b) => a - b);
  const out = [];
  let prev = -1;
  for (const idx of sorted) {
    const gap = idx - prev - 1;
    if (gap > 0) out.push(`... [TRUNCATED ${gap} ${gap === 1 ? "LINE" : "LINES"}] ...`);
    out.push(lines[idx]);
    prev = idx;
  }
  const tailGap = lines.length - 1 - prev;
  if (tailGap > 0) {
    out.push(`... [TRUNCATED ${tailGap} ${tailGap === 1 ? "LINE" : "LINES"}] ...`);
  }
  return out.join("\n");
}

/** Bounds an error-block body so its 80-col framed block fits within maxBlockBytes. */
export function boundErrorBlockBody(rawBody = "", maxBlockBytes = MAX_ERROR_BLOCK_BYTES) {
  const frameOverhead = DIVIDER_RULE.length * 2 + 3;
  const maxBodyBytes = Math.max(256, Number(maxBlockBytes || MAX_ERROR_BLOCK_BYTES) - frameOverhead);
  const truncLines = String(rawBody || "").split("\n").map((ln) => truncateDiagnosticLine(ln));
  const joined = truncLines.join("\n");
  if (Buffer.byteLength(joined, "utf8") <= maxBodyBytes) return joined;

  const selected = new Set();
  for (const idx of prioritizeBlockIndices(truncLines)) {
    selected.add(idx);
    const rendered = renderSelectedLines(truncLines, selected);
    if (Buffer.byteLength(rendered, "utf8") > maxBodyBytes) {
      selected.delete(idx);
    }
  }
  if (selected.size === 0) {
    return Buffer.from(truncLines[0] || "", "utf8").subarray(0, maxBodyBytes).toString("utf8");
  }
  return renderSelectedLines(truncLines, selected);
}

function formatCapturedLines(lines = []) {
  return lines.map((ln) => (ln ? truncateDiagnosticLine(` | ${ln}`) : " |")).join("\n");
}

function frameDividerBlock(bodyText = "") {
  let clean = String(bodyText || "").replace(/\r\n/g, "\n").replace(/\r/g, "\n").replace(/^\n+|\n+$/g, "");
  if (!clean) return "";
  const lead = `${DIVIDER_RULE}\n`;
  const tail = `\n${DIVIDER_RULE}`;
  if (clean.startsWith(lead) && clean.endsWith(tail)) {
    clean = clean.slice(lead.length, clean.length - tail.length).replace(/^\n+|\n+$/g, "");
    if (!clean) return "";
  }
  const bounded = boundErrorBlockBody(clean, MAX_ERROR_BLOCK_BYTES);
  return `${DIVIDER_RULE}\n${bounded}\n${DIVIDER_RULE}\n`;
}

function isAssertionErrorEvent(data = {}, isWrapper = false) {
  if (isWrapper) return false;
  const err = data?.details?.error;
  const failType = err?.failureType || err?.cause?.failureType || "";
  if (failType === "uncaughtException") return false;
  const cause = err && typeof err === "object" ? err.cause : null;
  if (cause && typeof cause === "object") {
    if (cause.code === "ERR_ASSERTION" || cause.name === "AssertionError") return true;
    const msg = String(cause.stack || cause.message || "");
    if (/^AssertionError\b/.test(msg)) return true;
    if (cause.name && cause.name !== "Error") return false;
  }
  return err?.code === "ERR_ASSERTION" || failType === "testCodeFailure";
}

function renderRecordDetails(rec, isVerbose) {
  if (rec.status === "F" || rec.status === "E") {
    const capturedBelow = rec.isCodeFailure
      ? rec.capturedOut
      : [...rec.capturedOut, ...rec.capturedErr];
    const stackLines = extractNodeFailureLines(
      rec.rawData,
      rec.isCodeFailure ? rec.capturedErr : []
    );
    const sections = [];
    if (capturedBelow.length > 0) {
      sections.push(formatCapturedLines(capturedBelow));
    }
    sections.push(`${rec.kind}: ${rec.fullLabel}\n${stackLines.join("\n")}`);
    return frameDividerBlock(sections.join("\n"));
  }
  const captured = [...rec.capturedOut, ...rec.capturedErr];
  if (!isVerbose || captured.length === 0) return "";
  return frameDividerBlock(formatCapturedLines(captured));
}

function renderClassBlock(clsName, rawEntries, isVerbose) {
  const entries = (rawEntries || []).slice().sort((a, b) => {
    if (a.method !== b.method) return a.method < b.method ? -1 : 1;
    return a.seq - b.seq;
  });
  let totalUs = 0;
  for (const rec of entries) totalUs += Math.max(0, Number(rec.durationUs) || 0);
  if (!isVerbose) {
    let passed = 0;
    let failed = 0;
    let skipped = 0;
    let failDetails = "";
    for (const rec of entries) {
      if (rec.status === "F" || rec.status === "E") {
        failed += 1;
        failDetails += renderRecordDetails(rec, false);
      } else if (rec.status === "s") {
        skipped += 1;
      } else {
        passed += 1;
      }
    }
    const line = formatConciseClassLine(clsName, passed, entries.length, failed, skipped, totalUs);
    return { block: `${line}\n${failDetails}`, totalUs };
  }
  let block = `${clsName}\n`;
  for (const rec of entries) {
    block += `${formatTestRow(rec.method, rec.durationUs, rec.status)}\n`;
    const details = renderRecordDetails(rec, true);
    if (details) block += details;
  }
  return { block, totalUs };
}

/** Buffers node --test outcomes by ClassName and flushes concise or verbose blocks. */
export default async function* wmcNodeTestReporter(source) {
  const isVerbose = TRUTHY_VERBOSE_RE.test(String(process.env.WMC_TEST_VERBOSE || "").trim());
  const suitesByKey = new Map();
  const stdoutByKey = new Map();
  const stderrByKey = new Map();
  const leafCountByKey = new Map();
  const failedLeafByKey = new Map();
  const recordsByClass = new Map();
  const lastRecordByClass = new Map();
  let lastRecord = null;
  let lastFailedRecord = null;
  const orphanNotes = [];
  const timings = [];
  let totalTests = 0;
  let failedTests = 0;
  let skippedTests = 0;
  let seqCounter = 0;

  const pushBuf = (store, key, msg) => {
    const lines = splitCleanLines(msg);
    if (lines.length === 0) return;
    const prev = store.get(key) || [];
    prev.push(...lines);
    store.set(key, prev);
  };

  const popBuf = (store, key) => {
    const cur = store.get(key) || [];
    store.delete(key);
    return cur;
  };

  const attachLateIo = (clsKey) => {
    const outRem = popBuf(stdoutByKey, clsKey);
    const errRem = popBuf(stderrByKey, clsKey);
    if (outRem.length === 0 && errRem.length === 0) return;
    const target =
      lastRecordByClass.get(clsKey) ||
      (errRem.length > 0 ? lastFailedRecord || lastRecord : lastRecord);
    if (target) {
      target.capturedOut.push(...outRem);
      target.capturedErr.push(...errRem);
    } else if (errRem.length > 0 || isVerbose) {
      orphanNotes.push(...outRem, ...errRem);
    }
  };

  const addRecord = (rec) => {
    const bucket = recordsByClass.get(rec.className) || [];
    bucket.push(rec);
    recordsByClass.set(rec.className, bucket);
    lastRecordByClass.set(rec.className, rec);
    lastRecord = rec;
    if (rec.status === "F" || rec.status === "E") lastFailedRecord = rec;
  };

  for await (const event of source) {
    if (!event || typeof event !== "object") continue;
    const data = event.data || {};
    const clsKey = classKeyFromEvent(data);
    const nesting = Number(data.nesting || 0);

    if (event.type === "test:stdout") {
      pushBuf(stdoutByKey, clsKey, data.message);
      continue;
    }
    if (event.type === "test:stderr") {
      pushBuf(stderrByKey, clsKey, data.message);
      continue;
    }
    if (event.type === "test:start") {
      const stack = suitesByKey.get(clsKey) || [];
      stack.length = nesting;
      stack[nesting] = String(data.name || "");
      suitesByKey.set(clsKey, stack);
      continue;
    }
    if (event.type !== "test:pass" && event.type !== "test:fail") continue;

    const isSuite = data.details?.type === "suite";
    const isWrapper = isFileWrapperName(data.name, data.file);
    const stack = (suitesByKey.get(clsKey) || []).slice(0, nesting);
    const durationUs = Math.max(0, Math.round(Number(data.details?.duration_ms || 0) * 1000));

    if (event.type === "test:pass") {
      if (isSuite || (isWrapper && (leafCountByKey.get(clsKey) || 0) > 0)) {
        attachLateIo(clsKey);
        continue;
      }
      totalTests += 1;
      leafCountByKey.set(clsKey, (leafCountByKey.get(clsKey) || 0) + 1);
      const isSkipped =
        (data.skip !== undefined && data.skip !== false) ||
        (data.todo !== undefined && data.todo !== false);
      if (isSkipped) skippedTests += 1;
      const { className, methodName, fullLabel } = splitNodeTestLabel(data.file, stack, data.name);
      timings.push([fullLabel, durationUs]);
      addRecord({
        className, method: methodName, fullLabel, durationUs,
        status: isSkipped ? "s" : ".", kind: "", isCodeFailure: false, rawData: data,
        capturedOut: popBuf(stdoutByKey, clsKey), capturedErr: popBuf(stderrByKey, clsKey),
        seq: seqCounter++,
      });
      continue;
    }

    const errObj = data.details?.error;
    const failType = errObj?.failureType || errObj?.cause?.failureType || "";
    if (
      (isSuite || isWrapper) &&
      failType === "subtestsFailed" &&
      (failedLeafByKey.get(clsKey) || 0) > 0
    ) {
      attachLateIo(clsKey);
      continue;
    }
    totalTests += 1;
    failedTests += 1;
    leafCountByKey.set(clsKey, (leafCountByKey.get(clsKey) || 0) + 1);
    failedLeafByKey.set(clsKey, (failedLeafByKey.get(clsKey) || 0) + 1);
    const { className, methodName, fullLabel } = splitNodeTestLabel(data.file, stack, data.name);
    timings.push([fullLabel, durationUs]);
    const isAssert = isAssertionErrorEvent(data, isWrapper);
    addRecord({
      className, method: methodName, fullLabel, durationUs,
      status: isAssert ? "F" : "E", kind: isAssert ? "FAIL" : "ERROR",
      isCodeFailure: failType === "testCodeFailure", rawData: data,
      capturedOut: popBuf(stdoutByKey, clsKey), capturedErr: popBuf(stderrByKey, clsKey),
      seq: seqCounter++,
    });
  }

  for (const key of new Set([...stdoutByKey.keys(), ...stderrByKey.keys()])) attachLateIo(key);

  const classTimings = {};
  const sortedClasses = Array.from(recordsByClass.keys()).sort((a, b) => (a < b ? -1 : a > b ? 1 : 0));
  for (const clsName of sortedClasses) {
    const { block, totalUs } = renderClassBlock(clsName, recordsByClass.get(clsName), isVerbose);
    classTimings[clsName] = totalUs;
    yield block;
  }

  if (orphanNotes.length > 0) yield frameDividerBlock(formatCapturedLines(orphanNotes));

  const metaPrefix = String(process.env.WMC_META_PREFIX || "").trim();
  if (metaPrefix) {
    const sortedSlow = timings.slice().sort((a, b) => b[1] - a[1]).slice(0, 10);
    const meta = {
      tests: totalTests, failed: failedTests, skipped: skippedTests,
      timings: sortedSlow, class_timings: classTimings,
    };
    yield `${metaPrefix}${JSON.stringify(meta)}\n`;
  }
}
