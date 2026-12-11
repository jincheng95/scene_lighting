// Diffing with no DOM: deep equality for the unsaved-changes guard, a line
// diff for import previews, and a summary of the server's catalogue diff.

export function deepEqual(a, b) {
  if (a === b) return true;
  if (typeof a !== typeof b || a === null || b === null || typeof a !== "object") return false;
  if (Array.isArray(a) !== Array.isArray(b)) return false;
  const ka = Object.keys(a);
  const kb = Object.keys(b);
  return ka.length === kb.length && ka.every((k) => Object.prototype.hasOwnProperty.call(b, k) && deepEqual(a[k], b[k]));
}

export function clone(value) {
  return value === undefined ? undefined : JSON.parse(JSON.stringify(value));
}

// Line diff by longest common subsequence. Returns [{op: " "|"+"|"-", line}].
// Long inputs fall back to a prefix/suffix trim so the table stays small.

export function lineDiff(before, after, limit = 1500) {
  const a = before.split("\n");
  const b = after.split("\n");
  let head = 0;
  while (head < a.length && head < b.length && a[head] === b[head]) head++;
  let tail = 0;
  while (tail < a.length - head && tail < b.length - head && a[a.length - 1 - tail] === b[b.length - 1 - tail]) tail++;
  const mid1 = a.slice(head, a.length - tail);
  const mid2 = b.slice(head, b.length - tail);
  const out = a.slice(0, head).map((line) => ({ op: " ", line }));
  if (mid1.length * mid2.length > limit * limit) {
    out.push(...mid1.map((line) => ({ op: "-", line })), ...mid2.map((line) => ({ op: "+", line })));
  } else {
    const n = mid1.length;
    const m = mid2.length;
    const dp = Array.from({ length: n + 1 }, () => new Uint32Array(m + 1));
    for (let i = n - 1; i >= 0; i--) for (let j = m - 1; j >= 0; j--) dp[i][j] = mid1[i] === mid2[j] ? dp[i + 1][j + 1] + 1 : Math.max(dp[i + 1][j], dp[i][j + 1]);
    let i = 0;
    let j = 0;
    while (i < n && j < m) {
      if (mid1[i] === mid2[j]) {
        out.push({ op: " ", line: mid1[i] });
        i++;
        j++;
      } else if (dp[i + 1][j] >= dp[i][j + 1]) out.push({ op: "-", line: mid1[i++] });
      else out.push({ op: "+", line: mid2[j++] });
    }
    while (i < n) out.push({ op: "-", line: mid1[i++] });
    while (j < m) out.push({ op: "+", line: mid2[j++] });
  }
  out.push(...a.slice(a.length - tail).map((line) => ({ op: " ", line })));
  return out;
}

// Changed lines with `context` unchanged lines around each, and "…" gaps.

export function compactDiff(rows, context = 2) {
  const keep = new Set();
  rows.forEach((r, i) => {
    if (r.op !== " ") for (let k = i - context; k <= i + context; k++) keep.add(k);
  });
  const out = [];
  let gap = false;
  rows.forEach((r, i) => {
    if (keep.has(i)) {
      out.push(r);
      gap = false;
    } else if (!gap) {
      out.push({ op: "…", line: "" });
      gap = true;
    }
  });
  return out;
}

// The server's import diff as one line per section.

export function summariseDiff(diff) {
  return Object.entries(diff).map(([section, part]) => {
    const changed = Object.keys(part.changed || {});
    const bits = [];
    if (part.added.length) bits.push(`${part.added.length} added`);
    if (part.removed.length) bits.push(`${part.removed.length} removed`);
    if (changed.length) bits.push(`${changed.length} changed`);
    return { section, text: bits.length ? bits.join(", ") : "no change", added: part.added, removed: part.removed, changed: part.changed || {} };
  });
}

export function diffIsEmpty(diff) {
  return Object.values(diff).every((p) => !p.added.length && !p.removed.length && !Object.keys(p.changed || {}).length);
}
