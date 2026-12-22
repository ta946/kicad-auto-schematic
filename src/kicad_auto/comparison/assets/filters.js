const term = document.querySelector("#term"),
  boxes = [...document.querySelectorAll("#fields input[data-primary]")];
const groups = [...document.querySelectorAll(".group")].map((g) => [
  g,
  [...g.closest("div").querySelectorAll("[data-primary]")],
]);
for (const [group, items] of groups)
  group.onchange = () => items.forEach((b) => (b.checked = group.checked));
const rows = [...document.querySelectorAll("tbody tr")].map((row) => [
  row,
  row.textContent.toLowerCase(),
]);
function filterRows() {
  for (const [group, items] of groups) {
    group.checked = items.every((b) => b.checked);
    group.indeterminate = !group.checked && items.some((b) => b.checked);
  }
  const selected = new Set(boxes.filter((b) => b.checked).map((b) => b.value)),
    query = term.value.toLowerCase().trim();
  let count = 0;
  for (const [row, text] of rows) {
    row.hidden = !selected.has(row.dataset.filter) || !text.includes(query);
    if (row.hidden) continue;
    const pairs = row.querySelectorAll(".pair");
    if (pairs.length) {
      const groupMatch = Array.from(row.cells)
        .slice(0, 3)
        .some((c) => c.textContent.toLowerCase().includes(query));
      for (const pair of pairs)
        pair.hidden = !groupMatch && !pair.textContent.toLowerCase().includes(query);
      row.hidden = !row.querySelector(".pair:not([hidden])");
    }
    if (!row.hidden) count++;
  }
  document.querySelector("#total").textContent = count + " of " + rows.length + " shown";
  document.querySelector("#empty").hidden = count > 0 || !rows.length;
}
for (const button of document.querySelectorAll(".bar button"))
  button.onclick = () => {
    for (const box of boxes)
      box.checked =
        button.id === "all" || (button.id === "important" && box.dataset.primary === "1");
    filterRows();
  };
document.querySelector("#fields").onchange = term.oninput = filterRows;
filterRows();
