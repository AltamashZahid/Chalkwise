NAME = "Highlight every occurrence…"
DESCRIPTION = "Ask for a word/phrase and highlight it everywhere in the document."


def run(api):
    term = api.ask_text("Highlight all occurrences of:", api.selected_text.strip(), NAME)
    if not term:
        return
    count = 0
    for page in api.doc:
        rects = page.search_for(term)
        for r in rects:
            annot = page.add_highlight_annot(r)
            annot.set_colors(stroke=api.color)
            annot.update()
        count += len(rects)
    api.status(f"Highlighted {count} occurrence(s) of '{term}'  (Ctrl+Z to undo)")
