import json
import logging

logger = logging.getLogger(__name__)

class AskUserTool:
    async def execute(self, content, ctx):
        """
        ask_user: the agent poses a multiple-choice question to the user to get a
        decision/clarification. This is a pure UI-control marker — no subprocess,
        no filesystem. It returns an `ask_user` payload that the agent loop turns
        into an `ask_user` SSE event and then ENDS the turn, so the chat waits for
        the user's selection (their choice arrives as the next message).
        """
        question, options, multi = "", [], False
        raw = (content or "").strip()
        try:
            parsed = json.loads(raw) if raw else {}
        except (ValueError, TypeError):
            parsed = {}

        if isinstance(parsed, dict):
            question = str(parsed.get("question", "")).strip()
            multi = bool(parsed.get("multi") or parsed.get("multiSelect"))
            for opt in (parsed.get("options") or []):
                if isinstance(opt, dict):
                    label = str(opt.get("label", "")).strip()
                    descr = str(opt.get("description", "")).strip()
                elif isinstance(opt, str):
                    label, descr = opt.strip(), ""
                else:
                    continue
                if label:
                    options.append({"label": label, "description": descr})
        else:
            question = raw

        if not question or len(options) < 2:
            return "ask_user: invalid", {
                "error": (
                    "ask_user needs a non-empty `question` and at least 2 `options` "
                    "(each an object with a `label`, optional `description`)."
                ),
                "exit_code": 1,
            }

        options = options[:6]  # keep the choice list sane
        desc = f"ask_user: {question[:80]}"
        labels = ", ".join(o["label"] for o in options)
        result = {
            "ask_user": {"question": question, "options": options, "multi": multi},
            "output": f"Asked the user: {question}\nOptions: {labels}\nAwaiting their selection.",
            "exit_code": 0,
        }
        logger.info("Tool executed: %s (%d options, multi=%s)", desc, len(options), multi)
        return desc, result

class RequestDecisionTool:
    async def execute(self, content, ctx):
        """
        request_decision: a CODE workspace agent flags a question only the
        operator can settle — WITHOUT ending the turn. The question lands in
        the CONDUCTOR NEEDS YOU queue (persistent, resolvable); the agent
        continues with its best default and the operator answers on their own
        time. Complements ask_user, which blocks the turn on a live choice.
        """
        raw = (content or "").strip()
        try:
            parsed = json.loads(raw) if raw else {}
        except (ValueError, TypeError):
            parsed = {}
        question = str(parsed.get("question", "")).strip() if isinstance(parsed, dict) else raw
        if not question:
            return "request_decision: invalid", {
                "error": "request_decision needs a non-empty `question`.",
                "exit_code": 1,
            }
        question = question[:2000]

        try:
            import uuid as _uuid
            from core.database import SessionLocal, WorkspaceAgentRun, SntnlNeedsYou
            session_id = ctx.get("session_id") if isinstance(ctx, dict) else None
            db = SessionLocal()
            try:
                run = None
                if session_id:
                    run = (
                        db.query(WorkspaceAgentRun)
                        .filter(WorkspaceAgentRun.session_id == session_id)
                        .order_by(WorkspaceAgentRun.started_at.desc())
                        .first()
                    )
                if run is None:
                    return "request_decision: no run", {
                        "error": (
                            "request_decision only works inside a CODE workspace "
                            "run — there is no run to attach the question to."
                        ),
                        "exit_code": 1,
                    }
                try:
                    run_meta = json.loads(run.meta) if run.meta else {}
                except (ValueError, TypeError):
                    run_meta = {}
                item = SntnlNeedsYou(
                    id=f"ny{_uuid.uuid4().hex[:12]}",
                    root_id=run.root_id,
                    chat_id=run_meta.get("chat_id") if isinstance(run_meta, dict) else None,
                    run_id=run.id,
                    kind="decision",
                    text=question,
                )
                db.add(item)
                db.commit()
            finally:
                db.close()
        except Exception as exc:
            logger.warning("request_decision failed: %s", exc)
            return "request_decision: failed", {
                "error": f"could not record the decision request: {exc}",
                "exit_code": 1,
            }
        desc = f"request_decision: {question[:80]}"
        logger.info("Tool executed: %s", desc)
        return desc, {
            "output": (
                "Recorded for the operator in the NEEDS YOU queue. Continue "
                "with your best default; do not wait for an answer."
            ),
            "exit_code": 0,
        }


class UpdatePlanTool:
    async def execute(self, content, ctx):
        """
        update_plan: the agent writes back to the active plan — tick an item done
        or revise steps (e.g. when the user asks to change something). Pure UI
        marker: returns a `plan_update` payload the agent loop turns into a
        `plan_update` SSE event; the frontend replaces the stored plan and refreshes
        the docked plan window. Does NOT end the turn.
        """
        raw = (content or "").strip()
        plan = ""
        try:
            parsed = json.loads(raw) if raw else {}
        except (ValueError, TypeError):
            parsed = {}

        if isinstance(parsed, dict) and parsed.get("plan"):
            plan = str(parsed.get("plan", "")).strip()
        else:
            plan = raw

        if not plan:
            return "update_plan: invalid", {
                "error": "update_plan needs a non-empty `plan` (the full updated checklist as markdown).",
                "exit_code": 1,
            }

        plan = plan[:8192]
        done = plan.count("- [x]") + plan.count("- [X]")
        total = done + plan.count("- [ ]")
        desc = f"update_plan: {done}/{total} done" if total else "update_plan"
        result = {
            "plan_update": {"plan": plan},
            "output": f"Plan updated ({done}/{total} steps complete)." if total else "Plan updated.",
            "exit_code": 0,
        }
        logger.info("Tool executed: %s", desc)
        return desc, result