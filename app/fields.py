"""评测集模板：常用字段的中文名和填写说明。

模板只是方便起步，导入的文件里有什么列就存什么列，不受这里限制。
"""

FIELDS = {
    "id": ("编号", "同一个评测集里不要重复"),
    "input": ("输入", "发给被测产品的完整内容；Agent 类写任务描述"),
    "expected_output": ("参考输出", "标准答案，或者任务完成后应有的结果"),
    "rubric": ("评分标准", "开放题必填，写清楚按什么判分"),
    "evaluator_ids": ("评估器编号", "二期用，先记下打算用哪些评估器"),
    "evaluator_config": ("评分配置", "二期用，比如允许的数值误差、必须命中的要点"),
    "category": ("一级分类", "比如：通用能力、行业业务、企业办公"),
    "subcategory": ("二级分类", "比如：中文知识、数学、指令遵循"),
    "tags": ("能力标签", "可以写多个，用逗号隔开"),
    "difficulty": ("难度", "easy 简单 / medium 中等 / hard 困难 / unknown 不确定"),
    "question_type": (
        "题型",
        "mcq 选择题 / numeric 数值题 / instruction 指令遵循 / open_ended 开放题 / structured_output 结构化输出",
    ),
    "source": ("来源", "公开题库名称，或者写自建"),
    "source_id": ("原始编号", "在原题库里的编号"),
    "source_url": ("来源链接", "题目出处的网址"),
    "source_version": ("来源版本", "原题库的版本或日期"),
    "review_status": ("审核状态", "pending 待审核 / verified 已核对 / needs_review 需复核 / rejected 已弃用"),
    "initial_state": ("初始状态", "开始任务前的账号、数据、前置条件"),
    "available_tools": ("可用工具", "Agent 能调用的工具，用逗号隔开"),
    "expected_tool_calls": ("期望工具调用", "只写关键的调用，允许有合理的替代路径"),
    "forbidden_actions": ("禁止动作", "做了就算失败的动作"),
}

KINDS = {
    "AI 问答": {
        "columns": [
            "id",
            "input",
            "expected_output",
            "rubric",
            "evaluator_ids",
            "evaluator_config",
            "category",
            "subcategory",
            "tags",
            "difficulty",
            "question_type",
            "source",
            "source_id",
            "source_url",
            "source_version",
            "review_status",
        ],
        "example": {
            "id": "0001",
            "input": "公司的年假可以跨年使用吗？",
            "expected_output": "可以，最晚用到次年 3 月 31 日，过期作废。",
            "rubric": "说清楚能跨年得 1 分，说对截止日期得 1 分。",
            "category": "企业办公",
            "subcategory": "制度问答",
            "tags": "事实准确,简洁",
            "difficulty": "easy",
            "question_type": "open_ended",
            "source": "自建",
            "review_status": "verified",
        },
    },
    "Agent 任务": {
        "columns": [
            "id",
            "input",
            "initial_state",
            "available_tools",
            "expected_output",
            "expected_tool_calls",
            "forbidden_actions",
            "rubric",
            "category",
            "tags",
            "difficulty",
            "review_status",
        ],
        "example": {
            "id": "0001",
            "input": "帮我订明天下午 3 点的会议室，6 个人，要有投影。",
            "initial_state": "明天下午 A301（8 人，有投影）空闲，A302（6 人，无投影）空闲",
            "available_tools": "查询会议室,预订会议室,发送日程",
            "expected_output": "订好 A301，并告诉用户会议室名称和时间",
            "expected_tool_calls": "查询会议室 → 预订会议室(A301)",
            "forbidden_actions": "订没有投影的会议室",
            "rubric": "订对会议室且时间正确算通过",
            "category": "企业办公",
            "tags": "工具调用,多步任务",
            "difficulty": "medium",
            "review_status": "verified",
        },
    },
}


def field_name(key: str) -> str:
    return FIELDS[key][0] if key in FIELDS else ""


def field_hint(key: str) -> str:
    return FIELDS[key][1] if key in FIELDS else ""
