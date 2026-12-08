import type { ReactNode } from "react";

/**
 * Renders the small Markdown subset the agent writes: headings, bullet and numbered lists,
 * **bold** and `code`. It builds React elements, never HTML, and drops links: the text can
 * quote supplier notes and other data typed by outsiders, so it must not inject markup or URLs.
 */
export function Markdown({ text }: { text: string }) {
  const blocks: ReactNode[] = [];
  let paragraph: string[] = [];
  let list: { indent: number; marker: string; text: string }[] = [];

  const flushParagraph = () => {
    if (paragraph.length) blocks.push(<p key={blocks.length}>{inline(paragraph.join(" "))}</p>);
    paragraph = [];
  };
  const flushList = () => {
    if (!list.length) return;
    const base = Math.min(...list.map((i) => i.indent));
    blocks.push(
      <div className="md-list" key={blocks.length}>
        {list.map((item, i) => (
          <div className="md-li" key={i} style={{ paddingLeft: 18 + Math.min(item.indent - base, 6) * 8 }}>
            <span className="md-marker">{item.marker}</span>
            {inline(item.text)}
          </div>
        ))}
      </div>,
    );
    list = [];
  };

  for (const raw of text.replace(/\r\n/g, "\n").split("\n")) {
    const line = raw.trimEnd();
    const heading = /^#{1,6}\s+(.*)$/.exec(line.trim());
    const item = /^(\s*)([-*+]|\d+[.)])\s+(.*)$/.exec(line);
    if (!line.trim()) {
      flushParagraph();
      flushList();
    } else if (heading) {
      flushParagraph();
      flushList();
      blocks.push(<div className="md-h" key={blocks.length}>{inline(heading[1])}</div>);
    } else if (item) {
      flushParagraph();
      const marker = /^\d/.test(item[2]) ? item[2].replace(")", ".") : "•";
      list.push({ indent: item[1].length, marker, text: item[3] });
    } else if (list.length) {
      list[list.length - 1].text += " " + line.trim(); // wrapped continuation of the last item
    } else {
      paragraph.push(line.trim());
    }
  }
  flushParagraph();
  flushList();
  return <div className="md">{blocks}</div>;
}

function inline(s: string): ReactNode[] {
  // Show link text without the URL: [text](url) -> text.
  const plain = s.replace(/\[([^\]]+)\]\([^)]*\)/g, "$1");
  return plain.split(/(\*\*[^*]+\*\*|`[^`]+`)/g).map((part, i) => {
    if (part.startsWith("**") && part.endsWith("**") && part.length > 4) return <strong key={i}>{part.slice(2, -2)}</strong>;
    if (part.startsWith("`") && part.endsWith("`") && part.length > 2) return <code key={i}>{part.slice(1, -1)}</code>;
    return part;
  });
}
