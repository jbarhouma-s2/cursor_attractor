"""Human-in-the-loop interviewer implementations."""

from __future__ import annotations

import select
import sys
import threading
from collections import deque
from typing import Callable, Deque, List, Optional, Tuple

from .models import Answer, AnswerValue, Option, Question, QuestionType


class Interviewer:
    """Abstract base class for human interaction."""

    def ask(self, question: Question) -> Answer:
        raise NotImplementedError

    def ask_multiple(self, questions: List[Question]) -> List[Answer]:
        return [self.ask(q) for q in questions]

    def inform(self, message: str, stage: str = "") -> None:
        pass


class AutoApproveInterviewer(Interviewer):
    """Always selects YES / first option. Used for automation and CI."""

    def ask(self, question: Question) -> Answer:
        if question.type in (QuestionType.YES_NO, QuestionType.CONFIRMATION):
            return Answer(value=AnswerValue.YES)
        if question.type == QuestionType.MULTIPLE_CHOICE and question.options:
            opt = question.options[0]
            return Answer(value=opt.key, selected_option=opt)
        return Answer(value="auto-approved", text="auto-approved")

    def inform(self, message: str, stage: str = "") -> None:
        print(f"[INFO] {message}")


def _normalize_response(resp: str, options: List[Option]) -> Optional[Option]:
    """Try to match a user response to an option."""
    resp = resp.strip().upper()
    # Exact key match
    for opt in options:
        if opt.key.upper() == resp:
            return opt
    # Prefix match on label
    for opt in options:
        if opt.label.upper().startswith(resp):
            return opt
    return None


class ConsoleInterviewer(Interviewer):
    """Read from stdin, write to stdout."""

    def ask(self, question: Question) -> Answer:
        from .events import EventType, Event, EventEmitter
        print(f"\n[?] {question.text}")

        if question.type == QuestionType.MULTIPLE_CHOICE:
            for opt in question.options:
                print(f"  [{opt.key}] {opt.label}")

            if question.timeout_seconds is not None:
                resp = _read_with_timeout("Select: ", question.timeout_seconds)
                if resp is None:
                    if question.default is not None:
                        return question.default
                    return Answer(value=AnswerValue.TIMEOUT)
            else:
                resp = input("Select: ")

            selected = _normalize_response(resp, question.options)
            if selected:
                return Answer(value=selected.key, selected_option=selected)
            # Fallback to first option
            if question.options:
                opt = question.options[0]
                return Answer(value=opt.key, selected_option=opt)
            return Answer(value=AnswerValue.SKIPPED)

        if question.type in (QuestionType.YES_NO, QuestionType.CONFIRMATION):
            if question.timeout_seconds is not None:
                resp = _read_with_timeout("[Y/N]: ", question.timeout_seconds)
                if resp is None:
                    return Answer(value=AnswerValue.TIMEOUT)
            else:
                resp = input("[Y/N]: ")
            val = AnswerValue.YES if resp.strip().lower().startswith("y") else AnswerValue.NO
            return Answer(value=val)

        if question.type == QuestionType.FREEFORM:
            if question.timeout_seconds is not None:
                resp = _read_with_timeout("> ", question.timeout_seconds)
                if resp is None:
                    return Answer(value=AnswerValue.TIMEOUT)
            else:
                resp = input("> ")
            return Answer(text=resp)

        return Answer(value=AnswerValue.SKIPPED)

    def inform(self, message: str, stage: str = "") -> None:
        prefix = f"[{stage}] " if stage else ""
        print(f"{prefix}{message}")


def _read_with_timeout(prompt: str, timeout: float) -> Optional[str]:
    """Read a line from stdin with a timeout. Returns None on timeout."""
    print(prompt, end="", flush=True)
    try:
        ready, _, _ = select.select([sys.stdin], [], [], timeout)
        if ready:
            return sys.stdin.readline().rstrip("\n")
        return None
    except Exception:
        return None


class CallbackInterviewer(Interviewer):
    """Delegate to a provided callback function."""

    def __init__(self, callback: Callable[[Question], Answer]) -> None:
        self._callback = callback

    def ask(self, question: Question) -> Answer:
        return self._callback(question)


class QueueInterviewer(Interviewer):
    """Read answers from a pre-filled queue. Used for deterministic testing."""

    def __init__(self, answers: Optional[List[Answer]] = None) -> None:
        self._queue: Deque[Answer] = deque(answers or [])

    def enqueue(self, answer: Answer) -> None:
        self._queue.append(answer)

    def ask(self, question: Question) -> Answer:
        if self._queue:
            return self._queue.popleft()
        return Answer(value=AnswerValue.SKIPPED)


class RecordingInterviewer(Interviewer):
    """Wrap another interviewer and record all question-answer pairs."""

    def __init__(self, inner: Interviewer) -> None:
        self._inner = inner
        self.recordings: List[Tuple[Question, Answer]] = []

    def ask(self, question: Question) -> Answer:
        answer = self._inner.ask(question)
        self.recordings.append((question, answer))
        return answer

    def inform(self, message: str, stage: str = "") -> None:
        self._inner.inform(message, stage)
