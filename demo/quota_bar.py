# 桌面额度条：读取 quota.json 并在右下角置顶显示剩余百分比
import json

def load_quota():
    with open('quota.json', encoding='utf-8') as f:
        return json.load(f)['remaining_percent']
