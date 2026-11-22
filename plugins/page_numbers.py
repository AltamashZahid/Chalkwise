NAME = "Stamp page numbers"
DESCRIPTION = "Write 'Page X of N' at the bottom of every page."


def run(api):
    if not api.confirm("Add page numbers to every page?", NAME):
        return
    n = api.doc.page_count
    for i, page in enumerate(api.doc):
        r = page.rect
        page.insert_text((r.width / 2 - 30, r.height - 20), f"Page {i + 1} of {n}",
                         fontsize=9, color=(0.4, 0.4, 0.4))
    api.status(f"Numbered {n} pages  (Ctrl+Z to undo)")
