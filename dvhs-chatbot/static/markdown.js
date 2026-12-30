// Turns the reply's Markdown into page elements. It never uses innerHTML, so a
// reply can't inject code into the page.

const INLINE_MARKDOWN = new RegExp(
  [
    /\*\*(?<bold>.+?)\*\*/,
    /\*(?<italics>[^\s*][^*]*)\*/,
    /\[(?<label>[^\]]+)\]\((?<url>(?:https?:\/\/|mailto:|tel:)[^\s)]+)\)/,
    /(?<email>[\w.+-]+@[\w-]+(?:\.[\w-]+)+)/,
    /(?<phone>\(?\b\d{3}\)?[-. ]\d{3}[-. ]\d{4}\b)/,
  ].map((pattern) => pattern.source).join("|"),
  "g",
);

function addMarkdown(parent, text) {
  const lines = text.split("\n").map((line) => line.trim());
  let list = null;
  let tableRows = [];

  for (const [index, line] of lines.entries()) {
    if (line.startsWith("|")) {
      tableRows.push(line);
      if (!lines[index + 1]?.startsWith("|")) {
        addTable(parent, tableRows);
        tableRows = [];
        list = null;
      }
      continue;
    }

    const listItem = line.match(/^([-*•]|\d+[.)])\s+(.*)/);
    if (listItem) {
      const [, marker, content] = listItem;
      const tag = /\d/.test(marker) ? "ol" : "ul";
      if (list?.localName !== tag) {
        list = addElement(parent, tag);
        if (tag === "ol") list.start = parseInt(marker, 10);
      }
      addInlineMarkdown(addElement(list, "li"), content);
      continue;
    }

    const isDivider = /^([-*_]\s*){3,}$/.test(line);
    if (!line || isDivider) continue; // A blank line doesn't end a list.
    list = null;
    const heading = line.match(/^#{1,6}\s+(.*)/);
    if (heading) addInlineMarkdown(addElement(parent, "h3"), heading[1]);
    else addInlineMarkdown(addElement(parent, "p"), line);
  }
}

function addTable(parent, rows) {
  const isSeparator = (row) => /^\|[\s:|-]*$/.test(row);
  const [headings, ...body] = rows
    .filter((row) => !isSeparator(row))
    .map((row) => row.replace(/^\||\|$/g, "").split("|").map((cell) => cell.trim()));
  if (!headings) return;

  const wrapper = addElement(parent, "div");
  wrapper.className = "table-wrapper";
  const table = addElement(wrapper, "table");
  const headingRow = addElement(addElement(table, "thead"), "tr");
  for (const text of headings) {
    const heading = addElement(headingRow, "th");
    heading.scope = "col";
    addInlineMarkdown(heading, text);
  }
  const tableBody = addElement(table, "tbody");
  for (const cells of body) {
    const row = addElement(tableBody, "tr");
    for (const text of cells) addInlineMarkdown(addElement(row, "td"), text);
  }
}

function addInlineMarkdown(parent, text) {
  text = text.replace(/(\d) ([AP]M)\b/g, "$1\u00a0$2"); // Keep "8:30 AM" on one line.
  let end = 0;
  for (const match of text.matchAll(INLINE_MARKDOWN)) {
    const { bold, italics, label, url, email, phone } = match.groups;
    parent.append(text.slice(end, match.index));
    if (bold) addInlineMarkdown(addElement(parent, "strong"), bold);
    else if (italics) addInlineMarkdown(addElement(parent, "em"), italics);
    else if (url) addLink(parent, url, label);
    else if (email) addLink(parent, `mailto:${email}`, email);
    else addLink(parent, `tel:${phone.replace(/\D/g, "")}`, phone);
    end = match.index + match[0].length;
  }
  parent.append(text.slice(end));
}

function addLink(parent, url, label) {
  const link = addElement(parent, "a");
  link.href = url;
  link.textContent = label.replaceAll("**", "");
  if (url.startsWith("http")) {
    link.target = "_blank";
    link.rel = "noopener";
  }
}

function addElement(parent, tag) {
  const element = document.createElement(tag);
  parent.append(element);
  return element;
}
