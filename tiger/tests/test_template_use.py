"""What tiger bench records of a run's templates (tiger/template_use.py)."""

import json

from tiger import bench, template_use

PROGRAM = '''
% step: who works when -> own template "rota", applied twice
__template__("rota").
    { duty(D) : day(D) }.
    __apply_template__("@dumbo/reachable nodes", (start, first)).
__end__.
__apply_template__("rota", (duty, cooks)).
__apply_template__("rota", (duty, cleans)).
__apply_template__("once"). __template__("once"). a. __end__.
% __apply_template__("@dumbo/clique").
%* __apply_template__("@dumbo/clique"). *%
b("50% off"). __apply_template__("@tiger/part").  % step 2: the rest -> own rule
'''


def test_the_templates_of_a_program_are_told_apart_and_counted():
    use = template_use.in_programs([PROGRAM, '__apply_template__("lib/x").\n'])
    assert use == {"library": {"@dumbo/reachable nodes": 1, "lib/x": 1}, "own": {"rota": 2, "once": 1},
                   "subproblems": {"@tiger/part": 1}, "defined": 2, "reused": ["rota"], "step_lines": 1}
    assert template_use.said(use) == "2 / 2 (1)" and template_use.said({}) == "-"


def test_the_template_tools_of_a_kilo_log_with_their_errors(tmp_path):
    def event(tool, **state):
        return json.dumps({"type": "tool_use", "part": {"tool": tool, "state": state}})
    log = tmp_path / "kilo.jsonl"
    log.write_text("\n".join([
        event("tiger_find_templates", status="error", error="Error executing tool find_templates"),
        event("tiger_find_templates", status="completed", output="The best matches, first:\n- ..."),
        event("tiger_template", status="completed", output="There is no template '@dumbo/x'."),
        event("tiger_template", status="completed", output='the template "@dumbo/y", which is hidden in this tree'),
        event("tiger_template", status="completed", output="@dumbo/clique: ..."),
        event("tiger_check", status="completed", output="ok")]) + "\n")
    run = bench.Run("p", 1, "", agent="kilo")
    bench.read_kilo(run, log)
    assert run.template_tools == {"find_templates": 2, "template": 3, "errors": 1, "missing": 2}
    run.templates = template_use.in_programs([PROGRAM])
    text = bench.summary([run], {})
    assert "| 1 / 2 (1) |" in text and text.splitlines()[4].count("|") == text.splitlines()[5].count("|") \
        == text.splitlines()[6].count("|")


def test_the_template_tools_of_claude_code_are_its_commands(tmp_path):
    def use(i, command):
        return {"type": "assistant", "message": {"id": f"m{i}", "content": [
            {"type": "tool_use", "id": f"t{i}", "name": "Bash", "input": {"command": command}}]}}

    def result(i, text, **more):
        return {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": f"t{i}",
                                                         "content": text, **more}]}}
    log = tmp_path / "claude-code.jsonl"
    log.write_text("\n".join(json.dumps(e) for e in [
        use(1, "tiger templates . --search a cycle"), result(1, "The best matches"),
        use(2, 'tiger templates . "@dumbo/x"'), result(2, [{"type": "text", "text": "There is no template"}]),
        use(3, "tiger templates . --search b"), result(3, "killed", is_error=True),
        use(4, "tiger check ."), {"type": "user", "message": {"content": "text"}},
        {"type": "result", "subtype": "success", "num_turns": 4}]) + "\n")
    run = bench.Run("p", 1, "", agent="claude-asp")
    bench.read_stream(run, log, lambda text: None)
    assert run.template_tools == {"find_templates": 2, "template": 1, "missing": 1, "errors": 1}


def test_the_template_tools_of_a_conversation_of_tiger():
    counts: dict = {}
    template_use.in_conversation(counts, {"messages": [
        {"parts": [{"part_kind": "tool-call", "tool_name": "find_templates", "tool_call_id": "a"},
                   {"part_kind": "tool-call", "tool_name": "template", "tool_call_id": "b"}]},
        {"parts": [{"part_kind": "tool-return", "tool_call_id": "a", "content": "The best matches"},
                   {"part_kind": "retry-prompt", "tool_call_id": "b", "content": "wrong arguments"}]}]})
    assert counts == {"find_templates": 1, "template": 1, "errors": 1}
    assert "0 of 0 runs" in template_use.total([{}], [counts]) and "1 failed" in template_use.total([{}], [counts])
