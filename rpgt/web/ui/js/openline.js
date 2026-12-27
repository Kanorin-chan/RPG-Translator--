// What the pages and the helper tell each other: which line is open, and that lines changed.
let line = null;            // {key, label} of the line open on Review or Lines seen
const lineFns = new Set();
const changeFns = new Set();

export const openLine = () => line;
export function setOpenLine(next) {
  line = next;
  for (const fn of lineFns) fn(line);
}
export const onOpenLine = (fn) => lineFns.add(fn);

// the helper or the word list changed lines or words: pages that list lines read them again
export const linesChanged = () => { for (const fn of changeFns) fn(); };
export const onLinesChanged = (fn) => changeFns.add(fn);
