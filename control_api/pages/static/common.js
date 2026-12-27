// Small helpers for the admin pages.

export const find = id => document.getElementById(id);

// Always textContent and never innerHTML, so that text from a customer or a model can't run as code.
export function add(parent, tag, text = "", className = "") {
  const element = document.createElement(tag);
  element.textContent = text;
  element.className = className;
  parent.append(element);
  return element;
}

// Calls our API. Without a valid session, goes to the login page.
export async function api(path, body) {
  const response = await fetch(path, body && {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
  if (response.status === 401) {
    location.href = "/login";
    return new Promise(() => {}); // the page is about to change, so nothing else should run
  }
  const answer = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(typeof answer.detail === "string" ? answer.detail : "this does not look right");
  return answer;
}

// Replaces the choices, but keeps the current one if it still exists.
export function fillSelect(select, choices) {
  const wanted = select.value;
  select.replaceChildren();
  choices.forEach(([value, title]) => { add(select, "option", title).value = value; });
  if (choices.some(([value]) => value === wanted)) select.value = wanted;
}

// Columns are [title, function that returns the text, "number" to align it right].
export function showTable(table, columns, rows, onClick) {
  table.replaceChildren();
  const head = add(table, "tr");
  columns.forEach(([title, , kind]) => add(head, "th", title, kind));
  for (const row of rows) {
    const line = add(table, "tr");
    columns.forEach(([, text, kind]) => {
      const cell = add(line, "td", text(row) ?? "–", kind);
      cell.title = cell.textContent; // a long name is cut off, so show all of it on hover
    });
    if (onClick) {
      line.className = "clickable";
      line.tabIndex = 0;
      line.onclick = () => onClick(row);
      line.onkeydown = event => event.key === "Enter" && onClick(row);
    }
  }
}

export const ms = value => value == null ? null : value < 1000 ? `${value} ms` : `${(value / 1000).toFixed(1)} s`;
export const percent = value => value == null ? null : `${(value * 100).toFixed(value > 0 && value < 0.1 ? 1 : 0)}%`;
export const rupees = value => `₹${value.toFixed(value < 1 ? 4 : 2)}`;
export const time = value => new Date(value).toLocaleString([], { dateStyle: "medium", timeStyle: "medium" });

find("logout")?.addEventListener("click", async () => {
  await fetch("/api/logout", { method: "POST" });
  location.href = "/login";
});
