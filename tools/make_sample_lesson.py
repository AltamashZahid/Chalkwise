"""Build samples/Elastic collision - lesson.pdf (the PDF handout with the animated lesson inside)."""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from PySide6.QtWidgets import QApplication  # noqa: E402


def main():
    QApplication(sys.argv)
    from app.lesson.engine import Lesson
    from app.lesson.handout import save_handout
    src = os.path.join(ROOT, "samples", "lessons", "elastic_collision.json")
    with open(src, encoding="utf-8") as f:
        lesson = Lesson(f.read(), voice=False)
    out = os.path.join(ROOT, "samples", "Elastic collision - lesson.pdf")
    save_handout(lesson, out)
    print("wrote", out)


if __name__ == "__main__":
    main()
