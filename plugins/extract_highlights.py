NAME = "Extract highlights && notes"
DESCRIPTION = "Collect all highlighted text and notes into a summary you can copy."


def run(api):
    out = []
    for a in api.pdf.annotations():
        text = a.get("text") or ""
        line = f"[p.{a['page'] + 1}] {a['type']}"
        if text:
            line += f': "{text}"'
        if a["content"]:
            line += f"\n    note: {a['content']}"
        out.append(line)
    if not out:
        api.message("No annotations in this document yet.", "Extract highlights")
    else:
        api.show_text("\n\n".join(out), f"{len(out)} annotations")
