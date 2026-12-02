"""规则库 YAML 持久化与审计轨迹测试。"""

import yaml

from bank_audit_agents import AuditTrail
from bank_audit_agents.core.orchestrator import AgentOrchestrator
from bank_audit_agents.tools.rules import RuleEngine, build_default_engine
from bank_audit_agents.utils.audit_trail import TrailEvent


class TestRuleYAML:
    def test_roundtrip(self):
        engine = build_default_engine()
        text = engine.to_yaml()
        data = yaml.safe_load(text)
        assert "rules" in data
        assert len(data["rules"]) == len(engine.rules)

        restored = RuleEngine.from_yaml(text)
        assert len(restored.rules) == len(engine.rules)
        assert restored.rules[0].to_dict() == engine.rules[0].to_dict()

    def test_from_yaml_bare_list(self):
        payload = [
            {
                "rule_id": "X-1",
                "name": "测试规则",
                "category": "credit",
                "severity": "high",
                "metric": "x",
                "operator": "lte",
                "threshold": 5.0,
            }
        ]
        engine = RuleEngine.from_yaml(yaml.safe_dump(payload, allow_unicode=True))
        assert len(engine.rules) == 1
        assert engine.rules[0].threshold == 5.0

    def test_from_yaml_file(self, tmp_path):
        engine = build_default_engine()
        path = tmp_path / "rules.yaml"
        path.write_text(engine.to_yaml(), encoding="utf-8")
        restored = RuleEngine.from_yaml_file(str(path))
        assert len(restored.rules) == len(engine.rules)

    def test_threshold_override_after_load(self):
        engine = RuleEngine.from_yaml(build_default_engine().to_yaml())
        first = engine.rules[0].rule_id
        old = engine.rules[0].threshold
        assert engine.override_threshold(first, old + 1)
        assert engine.get_rule(first).threshold == old + 1

    def test_repo_default_yaml_file(self):
        from pathlib import Path

        path = Path(__file__).resolve().parents[1] / "config" / "rules.yaml"
        assert path.exists()
        engine = RuleEngine.from_yaml_file(str(path))
        assert len(engine.rules) >= 28


class TestAuditTrail:
    def test_record_and_query(self, tmp_path):
        trail = AuditTrail(str(tmp_path / "trail.db"))
        trail.record("t1", "agent-a", "completed", 1.5, 3, summary={"description": "do something"})
        trail.record("t2", "agent-b", "failed", 0.5, error="boom")

        assert trail.count() == 2
        assert trail.query(task_id="t1")[0]["status"] == "completed"
        assert trail.query(task_id="t1")[0]["findings_count"] == 3
        assert trail.query(status="failed")[0]["error"] == "boom"

    def test_persistence_across_instances(self, tmp_path):
        db = str(tmp_path / "trail.db")
        AuditTrail(db).record("t1", "a", "completed")
        assert AuditTrail(db).count() == 1

    def test_event_to_dict(self):
        event = TrailEvent(task_id="t", agent_id="a", status="completed")
        assert event.to_dict()["task_id"] == "t"

    def test_orchestrator_accepts_trail(self, tmp_path):
        trail = AuditTrail(str(tmp_path / "trail.db"))
        orch = AgentOrchestrator(trail=trail)
        assert orch.trail is trail

    def test_orchestrator_default_no_trail(self):
        orch = AgentOrchestrator()
        assert orch.trail is None
