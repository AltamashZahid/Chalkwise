"""Make samples/Sample judgment (fictional).pdf: a short, entirely made-up appeal judgment with
numbered paragraphs, for trying the Study tools (labels, cite, notes export, case brief)."""
import os

import pymupdf

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "samples", "Sample judgment (fictional).pdf")

PARAS = [
    ("INTRODUCTION", None),
    (None, "This appeal concerns whether a café owner owed a duty of care to a customer who slipped on a "
           "freshly mopped floor, and whether the customer's own conduct reduces the damages payable."),
    (None, "This case and its parties are fictional. It was written as a teaching sample and is not a "
           "report of any real decision."),
    ("THE FACTS", None),
    (None, "On 3 March, the respondent, Ms Rowan Ellis, visited the Lantern Café, owned by the appellant, "
           "Mr Owen Harlow. A member of staff had mopped the floor near the counter ten minutes earlier. "
           "No warning sign was displayed."),
    (None, "Ms Ellis was reading her phone as she walked to the counter. She slipped on the wet floor and "
           "fractured her wrist. She could not work for eight weeks."),
    (None, "At trial, the judge found the appellant liable in negligence and awarded damages of 18,000, "
           "rejecting the argument that Ms Ellis was partly to blame. Mr Harlow appeals."),
    ("THE ISSUES", None),
    (None, "Two issues arise. First, did the appellant breach the duty of care he owed to customers on his "
           "premises? Second, should the damages be reduced for contributory negligence because the "
           "respondent was looking at her phone?"),
    ("THE LAW", None),
    (None, "An occupier owes visitors a duty to take such care as is reasonable in all the circumstances to "
           "see that they will be reasonably safe in using the premises. The standard is that of the "
           "reasonable person; the occupier is not an insurer against every accident."),
    (None, "Where a claimant fails to take reasonable care for their own safety and that failure contributes "
           "to the damage, the court may reduce the damages to the extent it thinks just and equitable, "
           "having regard to the claimant's share in the responsibility."),
    ("ISSUE 1: BREACH", None),
    (None, "A wet floor in a busy café is an obvious and well-known hazard. The precaution needed to guard "
           "against it, a warning sign costing very little, was simple and cheap. Leaving a freshly mopped "
           "floor unmarked at the counter, where every customer must walk, fell below the standard of a "
           "reasonable occupier."),
    (None, "We therefore uphold the finding that the appellant breached his duty of care. The risk was "
           "foreseeable, the burden of precaution slight, and the injury of exactly the kind to be expected."),
    ("ISSUE 2: CONTRIBUTORY NEGLIGENCE", None),
    (None, "A reasonable customer walking through a café keeps a general lookout, but is entitled to assume "
           "that the floor is reasonably safe. Glancing at a phone while walking a few metres to a counter is "
           "commonplace. Even so, had Ms Ellis been looking ahead, she might well have noticed the damp sheen "
           "on the floor."),
    (None, "In our judgment, the trial judge was wrong to find no fault at all on the respondent's part. Her "
           "inattention was a modest but real contributing cause of the fall. Damages should be reduced by "
           "20 per cent."),
    (None, "We add, without deciding the point, that a different view might be taken where a customer is "
           "absorbed in a phone in a place where hazards are plainly to be expected, such as a building site."),
    ("DISSENT (MORGAN J)", None),
    (None, "I agree that the appellant was in breach, but I would not reduce the damages. The whole point of "
           "a warning sign is that customers need not scan the floor for hidden dangers. To blame Ms Ellis for "
           "failing to spot a hazard the appellant chose not to mark shifts responsibility to the wrong person."),
    ("CONCLUSION", None),
    (None, "By a majority, the appeal is allowed in part. The finding of liability stands. The damages are "
           "reduced by 20 per cent for contributory negligence, from 18,000 to 14,400."),
]

CSS = """
* { font-family: serif; }
body { font-size: 11pt; line-height: 1.35; }
h1 { font-size: 15pt; text-align: center; margin-bottom: 2pt; }
p.c { text-align: center; margin: 0; font-size: 10pt; }
h2 { font-size: 11pt; margin-top: 12pt; margin-bottom: 4pt; letter-spacing: 1px; }
p { text-align: justify; margin: 0 0 7pt 0; }
"""


def main():
    parts = ["<h1>HARLOW v ELLIS</h1>",
             "<p class='c'>[2026] Sample App 14 &middot; Court of Appeal (fictional)</p>",
             "<p class='c'>Before: Patel LJ, Okafor LJ and Morgan J</p>",
             "<p class='c'><i>A fictional judgment for practising with the Study tools.</i></p>"]
    n = 0
    for head, text in PARAS:
        if head:
            parts.append(f"<h2>{head}</h2>")
        else:
            n += 1
            parts.append(f"<p>{n}.&nbsp;&nbsp;{text}</p>")
    story = pymupdf.Story(html="".join(parts), user_css=CSS)
    writer = pymupdf.DocumentWriter(OUT)
    box = pymupdf.paper_rect("a4")
    where = box + (72, 72, -72, -72)
    more = True
    while more:
        dev = writer.begin_page(box)
        more, _ = story.place(where)
        story.draw(dev)
        writer.end_page()
    writer.close()
    doc = pymupdf.open(OUT)
    doc.set_metadata({"title": "Harlow v Ellis (fictional)", "subject": "Sample judgment"})
    doc.saveIncr()
    print(OUT, doc.page_count, "pages")


if __name__ == "__main__":
    main()
