"""Generate a lesson directly with Claude (Anthropic API).

The app's built-in instructions (prompt.md) go in the system prompt (cached, so fix-up rounds are
cheap). The answer is checked by the lesson engine; if the checker finds problems (bad maths,
things off screen, overlapping labels), they are sent back in the same conversation and Claude
fixes them, up to MAX_FIX_ROUNDS times. Runs in a worker thread; the UI gets Qt signals.

The API key is the user's own: stored in Windows Credential Manager (keyring), or taken from the
usual ANTHROPIC_API_KEY / `ant auth login` credentials.
"""
from __future__ import annotations

from PySide6.QtCore import QObject, QThread, Signal

MODELS = [
    ("claude-opus-5-5", "Claude Opus 5.5 — best lessons"),
    ("claude-sonnet-5-5", "Claude Sonnet 5.5 — faster, cheaper"),
    ("claude-haiku-5-5", "Claude Haiku 5.5 — cheapest, simpler lessons"),
]
DEFAULT_MODEL = "claude-opus-5-5"
# $ per million tokens: input, cache write, cache read, output (Anthropic list prices)
PRICES = {
    "claude-opus-5-5": (4.0, 5.0, 0.20, 20.0),
    "claude-sonnet-5-5": (2.0, 2.5, 0.10, 10.0),
    "claude-haiku-5-5": (0.10, 0.125, 0.01, 0.50),
}
MAX_FIX_ROUNDS = 2
KEYRING_SERVICE = "PDFReader"
KEYRING_USER = "anthropic-api-key"


# ------------------------------------------------------------------ API key
def _key_file() -> str:
    import os

    from ..osutil import data_dir
    return os.path.join(data_dir(), "anthropic-key")


def get_key() -> str | None:
    """The user's key: system keyring first (Windows Credential Manager, GNOME Keyring/KWallet,
    macOS Keychain), then the private fallback file used where no keyring service runs."""
    try:
        import keyring
        k = keyring.get_password(KEYRING_SERVICE, KEYRING_USER)
        if k:
            return k
    except Exception:
        pass
    try:
        with open(_key_file(), encoding="utf-8") as f:
            return f.read().strip() or None
    except OSError:
        return None


def key_location() -> str:
    """Human description of where set_key() puts the key on this computer."""
    import sys
    try:
        import keyring
        from keyring.backends import fail
        kr = keyring.get_keyring()
        if not isinstance(kr, fail.Keyring) and kr.priority > 0:
            if sys.platform == "win32":
                return "Windows Credential Manager"
            if sys.platform == "darwin":
                return "the macOS Keychain"
            return "your desktop's keyring (GNOME Keyring / KWallet)"
    except Exception:
        pass
    return "a private file only your user account can read"


def set_key(key: str | None) -> None:
    import os
    path = _key_file()
    if key:
        try:
            import keyring
            keyring.set_password(KEYRING_SERVICE, KEYRING_USER, key.strip())
            if os.path.exists(path):
                os.remove(path)
            return
        except Exception:
            pass        # no keyring service (e.g. a minimal Linux desktop): private file instead
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(key.strip())
    else:
        try:
            import keyring
            keyring.delete_password(KEYRING_SERVICE, KEYRING_USER)
        except Exception:
            pass
        if os.path.exists(path):
            os.remove(path)


def _client():
    import anthropic
    key = get_key()
    return anthropic.Anthropic(api_key=key) if key else anthropic.Anthropic()


def cost_of(model: str, usage) -> float:
    pin, pwrite, pread, pout = PRICES.get(model, PRICES[DEFAULT_MODEL])
    return ((usage.input_tokens or 0) * pin + (getattr(usage, "cache_creation_input_tokens", 0) or 0) * pwrite
            + (getattr(usage, "cache_read_input_tokens", 0) or 0) * pread + (usage.output_tokens or 0) * pout) / 1e6


class AuthMissing(Exception):
    pass


# ------------------------------------------------------------------ worker
class Generator(QObject):
    status = Signal(str)            # human-readable progress
    finished = Signal(str, list, float)   # lesson JSON text, remaining problems, cost in $
    failed = Signal(str, bool)      # message, needs_key

    def __init__(self, system_prompt: str, task: str, model: str = DEFAULT_MODEL):
        super().__init__()
        self.system_prompt = system_prompt
        self.task = task
        self.model = model
        self._cancel = False

    def cancel(self):
        self._cancel = True

    def run(self):
        import anthropic
        try:
            self._run()
        except AuthMissing:
            self.failed.emit("Add your Anthropic API key to generate lessons directly.", True)
        except anthropic.AuthenticationError:
            self.failed.emit("The API key was rejected. Check it in AI settings.", True)
        except anthropic.PermissionDeniedError:
            self.failed.emit("This API key isn't allowed to use that model.", True)
        except anthropic.RateLimitError:
            self.failed.emit("The AI is rate-limited right now. Wait a minute and try again.", False)
        except anthropic.APIConnectionError:
            self.failed.emit("Can't reach the AI. Check your internet connection.", False)
        except anthropic.APIStatusError as e:
            self.failed.emit(f"The AI service returned an error ({e.status_code}): {e.message}", False)
        except _Cancelled:
            self.failed.emit("Cancelled.", False)
        except Exception as e:  # anything unexpected: show it rather than crash the app
            self.failed.emit(f"{type(e).__name__}: {e}", False)

    def _run(self):
        from .dialog import fix_prompt
        from .engine import Lesson, LessonError

        try:
            client = _client()
        except Exception as e:
            raise AuthMissing() from e
        system = [{"type": "text", "text": self.system_prompt, "cache_control": {"type": "ephemeral"}}]
        messages = [{"role": "user", "content": self.task}]
        best = None          # (problem count, text, problems)
        cost = 0.0
        for round_ in range(MAX_FIX_ROUNDS + 1):
            self.status.emit("Writing the lesson…" if round_ == 0 else f"Fixing what the checker found (round {round_})…")
            chars = 0
            try:
                with client.beta.messages.stream(
                    model=self.model,
                    max_tokens=64000,
                    thinking={"type": "adaptive"},
                    output_config={"effort": "high"},
                    betas=["server-side-fallback-2026-07-01"],
                    fallbacks="default",
                    system=system,
                    messages=messages,
                ) as stream:
                    for text in stream.text_stream:
                        if self._cancel:
                            raise _Cancelled()
                        chars += len(text)
                        if chars % 400 < len(text):
                            self.status.emit(("Writing the lesson…" if round_ == 0 else f"Fixing (round {round_})…")
                                             + f"  {chars:,} characters")
                    final = stream.get_final_message()
            except TypeError as e:
                if "api_key" in str(e) or "authentication" in str(e).lower():
                    raise AuthMissing() from e
                raise
            cost += cost_of(self.model, final.usage)
            if final.stop_reason == "refusal":
                raise RuntimeError("The AI declined to write this lesson. Try rephrasing the topic.")
            text = "".join(b.text for b in final.content if b.type == "text")
            if final.stop_reason == "max_tokens":
                problems = ["Your answer was cut off because it was too long. Make the lesson shorter "
                            "(fewer steps and objects) and reply with complete JSON."]
            else:
                self.status.emit("Checking the lesson…")
                try:
                    problems = list(Lesson(text, voice=False).warnings)
                except LessonError as e:
                    problems = [str(e)]
                    text_ok = False
                else:
                    text_ok = True
                if text_ok and (best is None or len(problems) < best[0]):
                    best = (len(problems), text, problems)
            if best is not None and best[0] == 0:
                break
            if round_ == MAX_FIX_ROUNDS:
                break
            # send the problems back in the same conversation (thinking blocks passed back unchanged)
            messages.append({"role": "assistant", "content": final.content})
            messages.append({"role": "user", "content": fix_prompt(problems)})
        if best is None:
            raise RuntimeError("The AI's answer couldn't be turned into a lesson:\n" + "\n".join(problems[:5]))
        self.finished.emit(best[1], best[2], cost)


class _Cancelled(Exception):
    pass


def start(system_prompt: str, task: str, model: str, parent) -> tuple[QThread, Generator]:
    """Run a Generator in a new thread. Keep references to both until it finishes."""
    thread = QThread(parent)
    gen = Generator(system_prompt, task, model)
    gen.moveToThread(thread)
    thread.started.connect(gen.run)
    gen.finished.connect(thread.quit)
    gen.failed.connect(thread.quit)
    thread.start()
    return thread, gen
