"""可選的 LLM 補翻（OpenAI 相容 Chat Completions API）。"""

from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Callable, Iterable

from .translator import Glossary

SYSTEM_PROMPT = """你是專業的軟體在地化譯者，負責將 Google Antigravity（AGY）桌面版介面從英文翻譯成台灣慣用的繁體中文（zh-TW）。

規則：
1. 只輸出 JSON，不要 markdown、不要解釋。
2. 使用台灣軟體介面慣用語：設定、檔案、資料夾、搜尋、說明、編輯、檢視、視窗、開發人員、擴充功能、終端機、原始碼、偵錯、帳戶、登入、登出、金鑰、網路、效能、外觀、通知、隱私權、授權、版本、更新、備份、還原、套用、重新整理、預設、進階、自訂。
3. 保留所有產品名稱、專有名詞、程式碼、變數、佔位符（如 {name}、%s、{{x}}）、快捷鍵（Ctrl+K）、斜線指令（/model、/plan）、@提及、#標籤、URL、檔案路徑，不要翻譯或改寫。
4. 譯文要簡短，適合按鈕、選單、提示文字；不要加句號，除非原文有。
5. 不確定的事業術語保留英文，或使用台灣業界常見說法。
6. 若原文只是指令、快捷鍵、網址或純技術符號，zh 直接保留原文。

輸出格式：
{"translations":[{"en":"原文","zh":"繁體中文"}]}
"""


@dataclass
class LlmConfig:
    base_url: str
    model: str
    api_key: str
    temperature: float = 0.2
    timeout: int = 60
    batch_size: int = 20


@dataclass
class LlmResult:
    translations: dict[str, str] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)
    raw: str = ""


class LlmError(Exception):
    pass


class LlmClient:
    def __init__(self, cfg: LlmConfig):
        self.cfg = cfg
        self.base = cfg.base_url.rstrip("/")
        if self.base.endswith("/chat/completions"):
            self.url = self.base
        else:
            self.url = self.base + "/chat/completions"

    def _request(self, messages: list[dict[str, str]], use_json_mode: bool = True) -> str:
        payload: dict = {
            "model": self.cfg.model,
            "messages": messages,
            "temperature": self.cfg.temperature,
        }
        if use_json_mode:
            payload["response_format"] = {"type": "json_object"}
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            self.url,
            data=data,
            method="POST",
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.cfg.api_key}",
                "User-Agent": "AGY-zh-TW/1.0",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=self.cfg.timeout) as resp:
                body = resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                detail = exc.read().decode("utf-8", errors="replace")[:800]
            except Exception:
                pass
            if use_json_mode and exc.code in (400, 404, 422):
                # 有些相容 API 不支援 response_format，退回一般模式
                return self._request(messages, use_json_mode=False)
            raise LlmError(f"API HTTP {exc.code}: {detail or exc.reason}") from exc
        except urllib.error.URLError as exc:
            raise LlmError(f"無法連線到 API：{exc.reason}") from exc
        try:
            obj = json.loads(body)
            return obj["choices"][0]["message"]["content"]
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise LlmError(f"API 回應格式不正確：{body[:500]}") from exc

    def translate_batch(self, texts: list[str]) -> LlmResult:
        if not texts:
            return LlmResult()
        user = json.dumps({"strings": texts}, ensure_ascii=False)
        content = self._request([
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user},
        ])
        return self._parse(content, texts)

    def _parse(self, content: str, requested: list[str]) -> LlmResult:
        result = LlmResult(raw=content)
        text = content.strip()
        # 去掉 markdown code fence
        if text.startswith("```"):
            text = re.sub(r"^```(?:json)?\s*", "", text)
            text = re.sub(r"\s*```$", "", text)
        try:
            obj = json.loads(text)
        except ValueError:
            m = re.search(r"\{.*\}", text, re.S)
            if not m:
                result.errors.append("LLM 回應不是有效 JSON")
                return result
            try:
                obj = json.loads(m.group(0))
            except ValueError:
                result.errors.append("LLM 回應 JSON 解析失敗")
                return result
        rows = obj.get("translations") if isinstance(obj, dict) else None
        if not isinstance(rows, list):
            # 也接受 {"en": "zh"} 直接映射
            if isinstance(obj, dict) and all(isinstance(v, str) for v in obj.values()):
                rows = [{"en": k, "zh": v} for k, v in obj.items()]
            else:
                result.errors.append("LLM 回應缺少 translations 陣列")
                return result
        req = set(requested)
        for row in rows:
            if not isinstance(row, dict):
                continue
            en = str(row.get("en", "")).strip()
            zh = str(row.get("zh", "")).strip()
            if en in req and zh:
                result.translations[en] = zh
        missing = req - set(result.translations)
        if missing:
            result.errors.append(f"LLM 漏翻 {len(missing)} 條")
        return result

    def test_connection(self) -> tuple[bool, str]:
        try:
            r = self.translate_batch(["Settings"])
            if r.translations.get("Settings"):
                return True, f"連線成功，測試翻譯：Settings → {r.translations['Settings']}"
            return False, "連線成功，但回應沒有有效翻譯。" + ("；".join(r.errors))
        except LlmError as exc:
            return False, str(exc)


def translate_pending(
    glossary: Glossary,
    cfg: LlmConfig,
    texts: Iterable[str],
    progress: Callable[[int, int, str], None] | None = None,
) -> tuple[dict[str, str], list[str]]:
    """批次補翻並用詞庫規則驗證；回傳 (通過的翻譯, 錯誤訊息)。"""
    client = LlmClient(cfg)
    all_texts = [t for t in dict.fromkeys(texts) if t.strip()]
    out: dict[str, str] = {}
    errors: list[str] = []
    total = len(all_texts)
    done = 0
    batch_size = max(1, min(100, cfg.batch_size))
    for i in range(0, total, batch_size):
        batch = all_texts[i : i + batch_size]
        try:
            result = client.translate_batch(batch)
        except LlmError as exc:
            errors.append(str(exc))
            done += len(batch)
            if progress:
                progress(done, total, str(exc))
            time.sleep(1.0)
            continue
        for en, zh in result.translations.items():
            check = glossary.validate(en, zh, "translated")
            if check.ok:
                out[en] = zh
            else:
                errors.append(f"{en[:40]}：{'；'.join(check.errors)}")
        done += len(batch)
        if progress:
            progress(done, total, f"已處理 {done}/{total}")
        time.sleep(0.3)
    return out, errors
