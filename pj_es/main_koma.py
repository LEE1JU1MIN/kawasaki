import os
import json
import re
import sys
import asyncio
from datetime import datetime
from typing import Optional
from dotenv import load_dotenv
from openai import AsyncOpenAI  # 非同期クライアント

# .envファイルから環境変数を読み込み
load_dotenv()

# 入力ファイル格納dir
INPUT_DIR = "inputs"

# 今回は 2 つ読む（試験問題 + 敷地モデル）
INPUT_FILES = [
    "ESTEP_kadaiset001_v1.md",
    "251024_敷地モデル化1.md",
]

# プロンプトファイル
SYSTEM_PROMPT_PATH   = "prompts/sys_koma.md"
INITIAL_PROMPT_PATH  = "prompts/user_ini_koma.md"
CONTINUE_PROMPT_PATH = "prompts/user_add.md"

# 出力ファイル格納dir
OUTPUT_DIR = "outputs"

# 出力はこれ1つ
OUTPUT_FILE = "object_raw.txt"

## OpenAI 設定
REASONING_EFFORT = "low"
TIMEOUT_SEC = 1800


class AzureAnalysisSession:
    def __init__(self):
        def require_env(name: str) -> str:
            val: Optional[str] = os.getenv(name)
            if not val:
                raise RuntimeError(f"環境変数 {name} が設定されていません")
            return val

        self.api_key = require_env("AZURE_OPENAI_API_KEY")
        self.base_url = require_env("AZURE_OPENAI_ENDPOINT")
        self.deployment_name = require_env("AZURE_DEPLOYMENT_NAME")

        self.client = AsyncOpenAI(
            api_key=self.api_key,
            base_url=self.base_url,
            timeout=TIMEOUT_SEC
        )

        self.messages = []

    def load_text_file(self, filepath):
        try:
            with open(filepath, 'r', encoding='utf-8') as f:
                return f.read().strip()
        except Exception as e:
            print(f"Error reading {filepath}: {e}")
            return ""

    def initialize_session(self, system_prompt_path):
        system_prompt = self.load_text_file(system_prompt_path)

        # JSON固定出力ルール
        format_instruction = (
            "\n\n【重要: JSON出力の厳守】\n"
            "必ず以下の形式のJSONのみを出力してください。\n"
            "{\n"
            '  "objects": [...],\n'
            '  "adjacency": [...],\n'
            '  "site_zoning": {...}\n'
            "}"
        )

        self.messages.append({"role": "system", "content": system_prompt + format_instruction})
        print(">> システム設定完了")

    def read_input_files(self, input_dir, target_filenames):
        combined = ""
        for filename in target_filenames:
            path = os.path.join(input_dir, filename)
            if os.path.exists(path):
                content = self.load_text_file(path)
                combined += f"\n--- Start {filename} ---\n{content}\n--- End {filename} ---\n"
                print(f"読み込み完了: {filename}")
            else:
                print(f"警告: {filename} 見つからず")
        return combined

    async def run_analysis(self, prompt_text, data_content=None):
        if not prompt_text:
            print(">> エラー: プロンプトが空です")
            return None

        if data_content:
            content = f"{prompt_text}\n\n## INPUT:\n{data_content}"
        else:
            content = prompt_text

        self.messages.append({"role": "user", "content": content})

        start = datetime.now()
        print(f">> [{start.strftime('%H:%M:%S')}] AI送信中...")

        try:
            response = await self.client.responses.create(
                model=self.deployment_name,
                input=self.messages,
                reasoning={"effort": REASONING_EFFORT},
                text={"verbosity": "low", "format": {"type": "json_object"}},
                max_output_tokens=40960
            )

            output = response.output_text
            self.messages.append({"role": "assistant", "content": output})

            print(">> AI応答受信完了")
            return output

        except Exception as e:
            print("API Error:", e)
            return None

    def save_output_raw(self, json_response):
        """生成されたJSONそのままを object_raw.txt に保存"""
        if not os.path.exists(OUTPUT_DIR):
            os.makedirs(OUTPUT_DIR)

        cleaned = json_response.strip()
        cleaned = re.sub(r"^```(?:json)?\n", "", cleaned)
        cleaned = re.sub(r"\n```$", "", cleaned)

        out_path = os.path.join(OUTPUT_DIR, OUTPUT_FILE)
        with open(out_path, "w", encoding="utf-8") as f:
            f.write(cleaned)

        print(f">> 保存完了: {out_path}")


# --- メイン実行 ---
async def main():
    session = AzureAnalysisSession()

    session.initialize_session(SYSTEM_PROMPT_PATH)

    # 🔥 敷地モデルも含めて読み込むよう変更済み
    input_data = session.read_input_files(INPUT_DIR, INPUT_FILES)

    print(">> 初回プロンプトを実行")
    initial_prompt = session.load_text_file(INITIAL_PROMPT_PATH)
    result = await session.run_analysis(initial_prompt, data_content=input_data)

    if result:
        session.save_output_raw(result)

    print("\n=== 継続モード ===")
    print("user_add.md を編集したら Enter。'exit' で終了。\n")

    while True:
        user_input = await asyncio.to_thread(input, ">> Enter で続行 > ")

        if user_input.strip().lower() in ["exit", "quit"]:
            print("終了します")
            break

        continue_prompt = session.load_text_file(CONTINUE_PROMPT_PATH)
        result = await session.run_analysis(continue_prompt)

        if result:
            session.save_output_raw(result)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass