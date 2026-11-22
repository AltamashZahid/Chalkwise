NAME = "Word count"
DESCRIPTION = "Count words and characters in the document (or in the selection)."
SHORTCUT = "Ctrl+Alt+W"


def run(api):
    sel = api.selected_text
    if sel:
        api.message(f"Selection: {len(sel.split())} words, {len(sel)} characters", NAME)
        return
    lines, total = [], 0
    for i, page in enumerate(api.doc):
        n = len(page.get_text("words"))
        total += n
        lines.append(f"Page {i + 1}: {n} words")
    api.show_text(f"Total: {total} words\n\n" + "\n".join(lines), NAME)
