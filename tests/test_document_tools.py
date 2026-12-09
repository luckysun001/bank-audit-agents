"""文档结构化抽取工具测试（纯文本，零外部依赖）。"""

from bank_audit_agents.tools.document_tools import (
    AMOUNT_UNIT_FACTORS,
    extract_amounts,
    extract_dates,
    extract_parties,
    extract_percentages,
    split_sections,
    summarize_document,
)


class TestExtractAmounts:
    def test_converts_units_to_yuan(self):
        items = extract_amounts("合同金额 100 万元，保证金 2.5 亿元，手续费 3000 元")
        values = {i["unit"]: i["value"] for i in items}
        assert values["万元"] == 100 * AMOUNT_UNIT_FACTORS["万元"]
        assert values["亿元"] == 2.5 * AMOUNT_UNIT_FACTORS["亿元"]
        assert values["元"] == 3000 * AMOUNT_UNIT_FACTORS["元"]

    def test_handles_thousands_separator(self):
        items = extract_amounts("授信额度 1,200,000 元")
        assert len(items) == 1
        assert items[0]["amount"] == 1_200_000
        assert items[0]["value"] == 1_200_000

    def test_records_position(self):
        text = "前置文本，金额 5 万元"
        items = extract_amounts(text)
        assert items[0]["position"] == text.index("5 万元")

    def test_no_amounts(self):
        assert extract_amounts("无任何数字") == []


class TestExtractPercentages:
    def test_fullwidth_and_halfwidth(self):
        items = extract_percentages("利率 4.35%，费率 2%")
        assert [i["value"] for i in items] == [4.35, 2.0]

    def test_no_percentages(self):
        assert extract_percentages("文本 123") == []


class TestExtractDates:
    def test_chinese_and_iso_dates(self):
        items = extract_dates("签署日 2024年3月15日，到期日 2025/06/01")
        normalized = [i["normalized"] for i in items]
        assert "2024-03-15" in normalized
        assert "2025-06-01" in normalized

    def test_invalid_month_is_skipped(self):
        assert extract_dates("2024年13月01日") == []

    def test_dedupes_same_normalized_date(self):
        items = extract_dates("2024-03-15 和 2024年3月15日")
        assert sum(i["normalized"] == "2024-03-15" for i in items) == 1


class TestExtractParties:
    def test_extracts_roles_and_names(self):
        items = extract_parties("甲方：某某银行，乙方：某某公司（盖章）")
        by_role = {i["role"]: i["name"] for i in items}
        assert by_role["甲方"] == "某某银行"
        assert by_role["乙方"] == "某某公司"

    def test_no_parties(self):
        assert extract_parties("普通文本") == []


class TestSplitSections:
    def test_splits_numbered_clauses(self):
        text = "前言\n第一条 定义\n内容一\n第二条 义务\n内容二"
        sections = split_sections(text)
        # 引导段单独成 section，随后两条各成一段
        assert len(sections) == 3
        assert sections[0]["content"] == "前言"
        assert "第一条" in sections[1]["content"]
        assert "第二条" in sections[2]["content"]
        assert [s["index"] for s in sections] == [0, 1, 2]

    def test_no_marks_returns_single_section(self):
        sections = split_sections("没有条款编号的整段文本")
        assert len(sections) == 1


class TestSummarizeDocument:
    def test_combines_all_extractors(self):
        text = (
            "甲方：某某银行，乙方：某某公司\n"
            "第一条 金额\n贷款 100 万元，利率 4.35%\n"
            "签署日 2024年3月15日\n"
        )
        summary = summarize_document(text)
        assert summary["length"] == len(text)
        assert summary["amount_count"] == 1
        assert summary["total_amount_yuan"] == 100 * AMOUNT_UNIT_FACTORS["万元"]
        assert summary["max_amount_yuan"] == summary["total_amount_yuan"]
        assert summary["percentages"] == [4.35]
        assert "2024-03-15" in summary["dates"]
        assert {p["role"] for p in summary["parties"]} == {"甲方", "乙方"}
        assert summary["section_count"] >= 1

    def test_empty_text(self):
        summary = summarize_document("")
        assert summary["amount_count"] == 0
        assert summary["total_amount_yuan"] == 0.0
        assert summary["percentages"] == []
        assert summary["dates"] == []
