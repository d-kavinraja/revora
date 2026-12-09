import type * as Monaco from 'monaco-editor';

/**
 * Lazy Monaco token colorizer for the diff viewer.
 *
 * `monaco.editor.colorize` only tokenizes text: it needs no editor instance,
 * no model and **no file content beyond the lines already present in the
 * structured diff**. This is deliberately not the Monaco side-by-side editor,
 * which would need the full old and new file contents (extra git reads,
 * full-file transfer and a much larger payload).
 *
 * The returned HTML is produced by Monaco from the input string; Monaco escapes
 * the text and only wraps tokens in `<span class="mtkN">`. The viewer is the
 * only caller and applies it with `dangerouslySetInnerHTML` — no other raw HTML
 * is ever rendered.
 */

type MonacoModule = typeof Monaco;

let monacoPromise: Promise<MonacoModule> | null = null;

/** Beyond this many characters highlighting adds cost without adding value. */
export const MAX_HIGHLIGHT_CHARS = 400_000;

function loadMonaco(): Promise<MonacoModule> {
  if (!monacoPromise) {
    monacoPromise = import('monaco-editor');
  }
  return monacoPromise;
}

function monacoThemeFor(appTheme: 'light' | 'dark'): string {
  return appTheme === 'dark' ? 'vs-dark' : 'vs';
}

/**
 * Escape HTML-significant characters in a string.
 *
 * Monaco's `editor.colorize` already escapes the text it tokenizes, so this is
 * the defensive boundary between the colorize output and
 * `dangerouslySetInnerHTML`: anything that reaches the DOM must be escaped.
 */
export function escapeHtmlText(text: string): string {
  return text
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

/**
 * Tokenize every line for a file (or the visible slice of it).
 *
 * Lines are tokenized independently so a `<span>` can never straddle a row
 * boundary. Multi-line constructs (block comments, template literals) therefore
 * highlight line-by-line, which is the acceptable trade-off for stable rows.
 */
export async function colorizeDiffLines(
  lines: string[],
  language: string,
  appTheme: 'light' | 'dark',
): Promise<string[]> {
  if (lines.length === 0) return [];
  const monaco = await loadMonaco();
  monaco.editor.setTheme(monacoThemeFor(appTheme));
  const known = monaco.languages.getLanguages().some((entry) => entry.id === language);
  const languageId = known ? language : 'plaintext';
  return Promise.all(
    lines.map((line) => monaco.editor.colorize(line.length > 0 ? line : ' ', languageId, { tabSize: 2 })),
  );
}
