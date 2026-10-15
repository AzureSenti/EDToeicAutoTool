"""Unit identity, completion evidence and action admission independent of the LLM."""

import hashlib
import json
import re
from dataclasses import dataclass, field

from quiz_navigation import advance_decision, advance_progress, navigation_intent, question_range
from drag_state import drag_context, leaves_drag_activity, placement_problem, placement_signature


def normalized(value):
    return " ".join(str(value).casefold().split())


def unit_number(value):
    match = re.search(r"\bunit\s+(\d+)\b", value, re.I)
    return str(int(match[1])) if match else None


def same_unit(left, right):
    a, b = unit_number(left), unit_number(right)
    if a and b:
        return a == b
    # Keep a numbered identity while accepting its title-only rendering inside a lesson.
    def title(value):
        return normalized(re.sub(r"^unit\s+\d+\s*[:.-]?\s*", "", value, flags=re.I))
    return bool(title(left)) and title(left) == title(right)


def forbidden_control(label):
    # Cover common camelCase ids/classes as well as visible/accessibility labels.
    label = re.sub(r"([a-z])([A-Z])", r"\1 \2", label)
    label = re.sub(r"[_-]+", " ", label).lower()
    if re.search(r"\b(show|reveal|view|see)\s+(?:the\s+|correct\s+)?answers?\b|\beye\b", label):
        return "Answer-reveal/eye controls are forbidden"
    if re.search(r"\b(microphone|start recording|record voice|record yourself|record answer)\b", label):
        return "Microphone/recording controls are forbidden; skip the speaking exercise"
    if re.search(r"\b(?:next|another|new)\s+unit\b", label):
        return "Starting another unit is forbidden"
    return None


def check_answer_control(label, metadata=''):
    identity = re.sub(r'([a-z])([A-Z])', r'\1 \2', metadata)
    identity = re.sub(r'[_-]+', ' ', identity)
    return bool(re.search(r'\bcheck\s+answers?\b', identity, re.I) or
                re.fullmatch(r'\s*check(?:\s*answers?)?(?:\s+Unit\s+\d+)?\s*', label, re.I))


SKIP_CHECK_MESSAGE = ('Check Answer is disabled by the user. Confirm all responses are entered, then use Next. '
                      'Do not grade answers or retry them because of correctness feedback.')


def test_in_progress(snapshot):
    site = snapshot.get('site', {})
    popup = site.get('unitTestPage') or {}
    return bool(site.get('incompleteSubmission') or popup.get('question') or
                (site.get('learning') and 'test' in site.get('step', '').casefold()
                 and (site.get('question') or site.get('testNavigation')) and not site.get('testScore')))


def source_key(snapshot):
    site = snapshot.get('site', {})
    return normalized(site.get('unit', '')) + '|' + normalized(site.get('lesson', ''))


def audio_context(snapshot):
    site = snapshot.get('site', {})
    popup = site.get('unitTestPage') or {}
    return json.dumps([snapshot.get('target_id'), site.get('unit') or popup.get('unit'),
                       site.get('lesson'), site.get('step'), site.get('question'),
                       question_range(snapshot), site.get('questionText')], ensure_ascii=False)


@dataclass
class RunState:
    unit: str | None = None
    status: str = "running"
    reason: str = ""
    steps: int = 0
    evidence: str = ""
    include_unit_test: bool = True
    source_text: dict[str, str] = field(default_factory=dict, repr=False)
    audio_text: dict[str, str] = field(default_factory=dict, repr=False)
    guard_rejections: int = 0
    test_advance_rejections: int = 0
    radio_recovery_attempts: int = 0
    last_stall: dict = field(default_factory=dict)
    _radio_recovery_progress: str | None = field(default=None, repr=False)
    _test_progress: str | None = field(default=None, repr=False)
    _guard_progress: tuple | None = field(default=None, repr=False)
    _last: tuple | None = field(default=None, repr=False)
    _repeats: int = field(default=0, repr=False)
    _fingerprint: str | None = field(default=None, repr=False)
    _unchanged: int = field(default=0, repr=False)

    def lock_unit(self, title, snapshot):
        title = title.strip()
        candidates = snapshot.get("units", []) + snapshot.get("activeUnits", [])
        cards = snapshot.get("currentUnitCards", [])
        if len({normalized(card["label"]) for card in cards}) > 1:
            return "More than one resumable unit is visible. Resolve the ambiguity before locking a unit"
        resolved = [card["label"] for card in cards if normalized(title) in
                    {normalized(card["title"]), normalized(card["label"]), normalized("Unit " + card["number"])}]
        matches = resolved or [candidate for candidate in candidates if
            normalized(title) == normalized(candidate) or
            (unit_number(title) and same_unit(title, candidate) and normalized(candidate).startswith(normalized(title) + " "))
        ]
        if not title or not matches:
            available = "; ".join(dict.fromkeys(candidates))[:400] or "none"
            return "No matching current unit detected. Recognized candidates: " + available + ". Do not repeat the same lock request or click Continue while unlocked; inspect the current unit card."
        numbered = {unit_number(x) for x in candidates if unit_number(x)}
        if len(numbered) > 1:
            return "More than one current unit is visible. Resolve the ambiguity before locking a unit"
        canonical = max(matches, key=len)
        if self.unit and not same_unit(self.unit, canonical):
            return "The unit is already locked; changing units is forbidden"
        self.unit = self.unit or canonical
        return None

    def observe(self, snapshot):
        if self.status != "running" or not self.unit:
            return
        units = snapshot.get("units", [])
        if len(units) == 1 and not same_unit(self.unit, units[0]):
            self.stop("blocked", "The visible unit changed. Stopped before any further exercise interaction")
            return
        evidence = self.completion_evidence(snapshot)
        if evidence:
            self.evidence = evidence
            self.stop("completed", "The requested scope has verified completion evidence: " + evidence)

    def completion_evidence(self, snapshot):
        if not self.unit or snapshot.get("login") or snapshot.get("error") or snapshot.get("conflict"):
            return ""
        if self.drag_progress_problem(snapshot):
            return ""
        current_matches = any(same_unit(self.unit, x) for x in snapshot.get("units", []))
        site = snapshot.get("site", {})
        lessons = site.get("lessons", [])
        required = [lesson for lesson in lessons if normalized(lesson.get("skill", "")) != "speaking"]
        if (current_matches and site.get("unit") and same_unit(self.unit, site["unit"])
                and required and all(lesson.get("status") == "completed" for lesson in required)
                and (not self.include_unit_test or site.get("unitTest", {}).get("status") == "completed")):
            suffix = " and the unit test" if self.include_unit_test else " (unit test excluded by run configuration)"
            return "The lesson menu marks every non-speaking lesson complete" + suffix
        # An optional site-specific selector must point to THIS unit's completion indicator.
        if current_matches and snapshot.get("completion"):
            return "Configured unit completion indicator is visible"
        for line in snapshot.get("text", "").splitlines():
            if re.fullmatch(
                r"(?:congratulations[!,. :]*\s*)?(?:unit(?:\s+\d+)?\s*[:\-]?\s+"
                r"(?:(?:is|has been)\s+)?(?:completed|complete|finished)|"
                r"(?:you (?:have )?)?(?:completed|finished)\s+(?:the\s+)?(?:current\s+)?unit(?:\s+\d+)?)[.!]?",
                line.strip(), re.I,
            ):
                # Avoid negations, incomplete status and labels for a different unit on the dashboard.
                if re.search(r"\b(?:not|incomplete|uncompleted)\b|\b(?:\d|\d\d)%", line, re.I):
                    continue
                number = unit_number(line)
                if (number and number == unit_number(self.unit)) or (not number and current_matches):
                    return line[:250]
        return ""

    def drag_progress_problem(self, snapshot):
        context = drag_context(snapshot)
        if not context:
            return None
        # The user chose answer -> Next. Placement remains required, grading is not.
        return placement_problem(snapshot)

    def recover_drag_navigation(self, snapshot):
        """Bound rejected navigation separately from dispatched actions.

        Opening/closing menus or choosing a different blocked index must not
        reset this budget. A changed activity or changed entered tiles can.
        """
        progress = (drag_context(snapshot), placement_signature(snapshot))
        if progress != self._guard_progress:
            self.guard_rejections = 0
        self._guard_progress = progress
        self.guard_rejections += 1
        if self.guard_rejections >= 6:
            site = snapshot.get('site', {})
            self.stop('blocked', 'The model repeatedly tried to leave unfinished work after current-activity guidance. '
                      + site.get('lesson', '') + ' / ' + site.get('step', '') + ': '
                      + (self.drag_progress_problem(snapshot) or 'Inspect current task progress.'))
        return self.guard_rejections

    def reject_test_advance(self, snapshot, problem):
        progress = json.dumps(advance_progress(snapshot), sort_keys=True, ensure_ascii=False)
        if progress != self._test_progress:
            self.test_advance_rejections = 0
        self._test_progress = progress
        self.test_advance_rejections += 1
        if self.test_advance_rejections >= 3:
            self.stop('blocked', 'Test navigation was rejected 3 times without an answer or question change. '
                      + problem)
        return self.test_advance_rejections

    def admit(self, name, params, snapshot, label="", control_type="", metadata=""):
        self.observe(snapshot)
        if self.status != "running":
            return self.reason
        if snapshot.get("login") or snapshot.get("conflict"):
            if name != "login_to_toeic":
                return "Authentication is required. Only the deterministic login tool may interact with this page"
        if name == 'click' and control_type not in {'radio', 'checkbox', 'text'} and check_answer_control(label, metadata):
            return SKIP_CHECK_MESSAGE
        if name == "done" and params.get("success", True):
            return "Unit completion has not been verified. Continue the current unit or report a blocked result"
        site = snapshot.get('site', {})
        if not test_in_progress(snapshot) and leaves_drag_activity(name, label, metadata):
            problem = self.drag_progress_problem(snapshot)
            if problem:
                return problem
        if site.get('incompleteSubmission') and name not in {'inspect_toeic', 'wait', 'done'}:
            return "Cancel the unanswered-questions warning and resume the Test. Never confirm this incomplete submission"
        if name == 'advance_test' and not self.unit:
            return "Lock the visible current unit before advancing a Test"
        if test_in_progress(snapshot):
            if name in {'switch', 'return_to_lesson'} or (name == 'click' and
                    re.search(r'^(?:x|home|(?:close|exit|quit)\s+(?:test|quiz))(?:\s+unit\s+\d+)?$|^Lesson\s+\d+', label, re.I)):
                return "A Test is in progress. Answer and use Next/Submit; do not leave or restart it because an answer is uncertain"
            if name == 'click' and re.search(r'\b(check|transcript|see text)\b', label, re.I):
                return "Test uses answer, Next, Submit. CHECK and transcript are not required"
            intent = navigation_intent(label) if name == 'click' else None
            if intent or name == 'advance_test':
                if not self.unit:
                    return "Lock the visible current unit before advancing a Test"
                kind, problem = advance_decision(snapshot)
                if problem:
                    return problem
                if intent and intent != kind:
                    return "The visible question counter requires " + kind.title() + ". Use advance_test instead of guessing a navigation button"
        elif name == 'click' and re.search(r'\b(next|start test)\b', label, re.I):
            if (site.get('transcript', {}).get('available') and source_key(snapshot) not in self.source_text
                    and audio_context(snapshot) not in self.audio_text):
                return "Read the available lesson transcript with read_transcript before advancing; playback alone is insufficient"
        if name in {"click", "input", "select_dropdown", "drag_and_drop", "answer_dropdown"}:
            problem = forbidden_control(label)
            if problem:
                return problem
            if control_type == "password":
                return "Credential fields are reserved for deterministic authentication"
            numbers = re.findall(r"\bunit\s+(\d+)\b", label, re.I)
            if numbers and (not self.unit or any(str(int(n)) != unit_number(self.unit) for n in numbers)):
                return "Lock the current unit first; controls for any other unit are blocked"
            if name in {"input", "drag_and_drop", "select_dropdown", "answer_dropdown"} or re.search(r"\b(check|next|continue|resume|start)\b", label, re.I):
                if not self.unit:
                    return "Call lock_current_unit with the visible current unit title before entering exercises"
            if name == "click" and not label.strip() and control_type not in {"radio", "checkbox", "text"}:
                return "This control has no identifying text/metadata; do not click an unidentified icon"
        return None

    def recover_selected_radio(self, snapshot, radio_id):
        progress = hashlib.sha256(json.dumps([snapshot.get('target_id'), advance_progress(snapshot)],
                                            sort_keys=True).encode()).hexdigest()
        if progress != self._radio_recovery_progress:
            self.radio_recovery_attempts = 0
        self._radio_recovery_progress = progress
        self.radio_recovery_attempts += 1
        self.last_stall = {'kind': 'already_selected_radio', 'control_id': radio_id,
                           'recovery_attempts': self.radio_recovery_attempts,
                           **self.activity_location(snapshot)}
        if self.radio_recovery_attempts >= 6:
            self.stop('blocked', 'The agent requested already-selected radio answers 6 times without answer/question progress '
                      'despite recovery guidance. Last control: ' + radio_id + '. '
                      'Inspect unanswered radio groups, then use Next without Check; the repeated click was not executed.')
        return self.radio_recovery_attempts

    @staticmethod
    def activity_location(snapshot):
        site = snapshot.get('site', {})
        return {key: site.get(key) for key in ('lesson', 'step', 'question')}

    def track_action(self, name, params, snapshot, label=""):
        fingerprint = hashlib.sha256(json.dumps({k: snapshot.get(k) for k in
            ("url", "text", "units", "scroll", "checked", "site")}, sort_keys=True).encode()).hexdigest()
        # Replace unstable DOM indices with semantic identity for repetition detection.
        stable_params = {k: v for k, v in params.items() if k not in {"index", "seconds"}}
        signature = (fingerprint, name, label, json.dumps(stable_params, sort_keys=True))
        self._repeats = self._repeats + 1 if signature == self._last else 1
        self._unchanged = self._unchanged + 1 if fingerprint == self._fingerprint else 1
        self._last, self._fingerprint = signature, fingerprint
        if self._repeats >= 3 or self._unchanged >= 12:
            self.last_stall = {'kind': 'no_observable_progress', 'action': name,
                               'consecutive_repeats': self._repeats, 'unchanged_actions': self._unchanged,
                               **self.activity_location(snapshot)}
            self.stop("blocked", f"Repeated actions made no observable progress: action={name}, "
                      f"same_action={self._repeats}, unchanged_actions={self._unchanged}; "
                      "inspect last_stall in state.json before resuming")
            return self.reason
        return None

    def stop(self, status, reason):
        if self.status == "running":
            self.status, self.reason = status, reason

    def save(self, path, redactor):
        data = {k: redactor(getattr(self, k)) if isinstance(getattr(self, k), str) else getattr(self, k)
                for k in ("unit", "status", "reason", "steps", "evidence", "include_unit_test", "guard_rejections", "test_advance_rejections", "radio_recovery_attempts")}
        data['last_stall'] = {key: redactor(value) if isinstance(value, str) else value
                              for key, value in self.last_stall.items()}
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        temporary.replace(path)
