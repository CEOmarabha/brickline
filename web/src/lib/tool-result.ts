export interface ListOmission {
  path: string;
  kept: number;
  total: number;
}

const TOO_LARGE_NOTE = "Ask a narrower question or a smaller limit.";
const PARTIAL_NOTE = "Some list items were left out to fit. Say the list is partial and offer a narrower question.";

/**
 * Serializes a tool result for the model in at most `maxChars` characters and always as valid JSON.
 * When the full result is too long, the largest lists are halved until it fits and the reply says
 * which lists were shortened and by how much; cutting the JSON text would hand the model a broken
 * document with no sign that anything was missing.
 */
export function fitToolResult(result: unknown, maxChars: number): string {
  const full = JSON.stringify(result ?? null);
  if (full.length <= maxChars) return full;
  const copy: unknown = JSON.parse(full);
  const omitted = new Map<string, ListOmission>();
  for (let step = 0; step < 200; step++) {
    const target = largestList(copy);
    if (!target) break;
    const total = omitted.get(target.path)?.total ?? target.list.length;
    target.list.length = Math.max(1, Math.floor(target.list.length / 2));
    omitted.set(target.path, { path: target.path, kept: target.list.length, total });
    const text = JSON.stringify({
      result: copy,
      truncated: { original_chars: full.length, lists_shortened: [...omitted.values()], note: PARTIAL_NOTE },
    });
    if (text.length <= maxChars) return text;
  }
  return JSON.stringify({ error: "Result too large to send", original_chars: full.length, note: TOO_LARGE_NOTE });
}

/** The longest-serializing list with more than one item, with its JSON path ($.leads, $.rows[2].items). */
function largestList(value: unknown): { list: unknown[]; path: string } | null {
  let best: { list: unknown[]; path: string; size: number } | null = null;
  const visit = (node: unknown, path: string) => {
    if (Array.isArray(node)) {
      if (node.length > 1) {
        const size = JSON.stringify(node).length;
        if (!best || size > best.size) best = { list: node, path, size };
      }
      node.forEach((item, i) => visit(item, `${path}[${i}]`));
    } else if (node !== null && typeof node === "object") {
      for (const [key, child] of Object.entries(node)) visit(child, `${path}.${key}`);
    }
  };
  visit(value, "$");
  return best;
}
