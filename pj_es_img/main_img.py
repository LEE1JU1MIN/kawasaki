import os
import glob
import json
import csv
import time
import re
import sys
import asyncio
import base64
from datetime import datetime
from dotenv import load_dotenv
from openai import AsyncOpenAI  # 非同期クライアント

# .envファイルから環境変数を読み込み
load_dotenv()

# 入力ファイル格納dir
INPUT_DIR = "outputs"

# 入力ファイル (画像ファイル名) ・・・下絵となる画像
INPUT_IMAGE_FILE = "layout.csv_f1.png"

# プロンプトファイル
# 画像生成のためのプロンプトとして利用
# SYSTEM_PROMPT_PATH   = "prompts/sys.md" # このコードでは未使用
INITIAL_PROMPT_PATH  = "prompts/user_ini_img.md"
CONTINUE_PROMPT_PATH = "prompts/user_add.md"

# 出力ファイル格納dir
OUTPUT_DIR = "outputs"

# タイムアウト(秒)
TIMEOUT_SEC = 1800


class AzureImageGenerationSession:
    def __init__(self):
        # AsyncOpenAIクライアント
        self.client = AsyncOpenAI(
            api_key=os.getenv("AZURE_OPENAI_API_KEY"),
            base_url=os.getenv("AZURE_OPENAI_ENDPOINT"),
            timeout=TIMEOUT_SEC,
        )
        # 画像生成モデルのデプロイ名を指定
        self.deployment_name = os.getenv("AZURE_IMAGE_DEPLOYMENT_NAME", "gpt-image-1")

    def load_text_file(self, filepath: str) -> str:
        """テキストファイルを読み込む"""
        try:
            with open(filepath, "r", encoding="utf-8") as f:
                return f.read().strip()
        except Exception as e:
            print(f"Error reading {filepath}: {e}")
            return ""

    def initialize_session(self):
        """セッション初期化（画像生成AIではシステムプロンプトは通常不要）"""
        print(">> 画像生成セッション初期化完了")
        print(f"使用モデル: {self.deployment_name}")
        # チャットAIと異なり、メッセージ履歴は保持しません。

    async def run_image_generation(self, prompt_text: str, input_image_path: str | None = None):
        """
        画像生成AIを実行する(非同期)
        - input_image_path が指定されていれば、その画像を元に images.edit で編集
        - 指定されていなければ、テキストのみの images.generate
        """
        if not prompt_text:
            print(">> エラー: プロンプトが空です。")
            return None

        start_time = datetime.now()
        time_str = start_time.strftime("%H:%M:%S")
        print(f"\n>> [{time_str}] AIへの画像生成リクエストを送信しました。思考中...")
        print("   (中断するには Ctrl+C を押してください)")

        try:
            # 下絵あり → 画像編集(Image Edit)
            if input_image_path:
                if not os.path.exists(input_image_path):
                    print(f">> エラー: 入力画像ファイルが見つかりません: {input_image_path}")
                    return None

                print(f">> 入力画像を使用して編集モードで生成: {input_image_path}")

                # with で開いてそのまま渡す（終了時に自動クローズ）
                with open(input_image_path, "rb") as img_file:
                    response = await self.client.images.edit(
                        model=self.deployment_name,  # gpt-image-1 デプロイ名
                        image=img_file,             # 下絵画像
                        prompt=prompt_text,         # テキストプロンプト
                        size="auto",           # 出力サイズ（サポートされるサイズの一つ）
                    )

            # 下絵なし → 通常のテキスト to 画像
            else:
                response = await self.client.images.generate(
                    model=self.deployment_name,    # 画像生成モデル
                    prompt=prompt_text,            # プロンプト
                    n=1,                           # 生成枚数
                    size="auto",              # 画像サイズ
                )

            # gpt-image-1 は base64 エンコードされた画像を返す
            if response.data and len(response.data) > 0 and response.data[0].b64_json:
                image_b64 = response.data[0].b64_json

                end_time = datetime.now()
                duration = end_time - start_time
                duration_str = str(duration).split(".")[0]

                print(f">> [{end_time.strftime('%H:%M:%S')}] 受信完了 (所要時間: {duration_str})")
                return image_b64
            else:
                print(">> エラー: b64_json が応答に含まれていません。")
                return None

        except (KeyboardInterrupt, asyncio.CancelledError):
            print("\n\n>> 【中断】ユーザー操作により生成をキャンセルしました。")
            return None

        except Exception as e:
            print(f"API Error: {e}")
            return None

    async def save_generated_image(self, image_b64: str, input_filename: str, output_dir: str):
        """生成された画像を指定のファイル名で保存 (base64 版)"""
        if not image_b64:
            return

        if not os.path.exists(output_dir):
            os.makedirs(output_dir)

        # 出力ファイル名を生成 (入力画像ファイル名 + "_gai.png")
        base_name, ext = os.path.splitext(input_filename)
        output_filename = f"{base_name}_gai.png"
        output_path = os.path.join(output_dir, output_filename)

        try:
            # base64 をバイナリに変換して保存
            image_bytes = base64.b64decode(image_b64)
            with open(output_path, "wb") as f:
                f.write(image_bytes)

            print(f">> 保存完了: {output_path}")

        except Exception as e:
            print(f">> 画像保存エラー: {e}")


# --- メイン実行フロー（非同期対応） ---
async def main():
    session = AzureImageGenerationSession()

    # 1. 初期化
    session.initialize_session()

    # 2. 入力画像パスの確認
    input_image_path = os.path.join(INPUT_DIR, INPUT_IMAGE_FILE)
    if not os.path.exists(input_image_path):
        print(f">> エラー: 下絵となる入力画像が存在しません: {input_image_path}")
        return
    else:
        print(f">> 下絵画像: {input_image_path}")

    # 3. プロンプト読み込み
    print(f">> 初回プロンプト({INITIAL_PROMPT_PATH})を読み込みます...")
    initial_prompt = session.load_text_file(INITIAL_PROMPT_PATH)
    if not initial_prompt:
        print("初回プロンプトファイルが見つからないか、空です。")
        return

    # 4. 初回実行（画像編集）
    print(f"--- 初回指示内容 ---\n{initial_prompt}\n----------------")
    result_image_b64 = await session.run_image_generation(
        initial_prompt,
        input_image_path=input_image_path,
    )

    if result_image_b64:
        # 画像を保存
        await session.save_generated_image(result_image_b64, INPUT_IMAGE_FILE, OUTPUT_DIR)

    # 5. 継続ループ (同じ下絵に対して追加プロンプトで再生成)
    print("\n" + "=" * 60)
    print("【継続モード】")
    print(f"追加指示ファイル: {CONTINUE_PROMPT_PATH}")
    print("上記のファイルを編集して新しい画像生成プロンプトを入力し、")
    print("準備ができたら [Enter] キーを押してください。")
    print("(終了する場合は 'exit' と入力してEnter)")
    print("=" * 60 + "\n")

    while True:
        try:
            # input()を非同期コンテキストで安全に実行
            user_input = await asyncio.to_thread(input, "USER [Enterで実行] > ")

            if user_input.strip().lower() in ["exit", "quit"]:
                print("終了します。")
                break

            # ここで追加プロンプトファイルを読み込む
            print(f">> 追加指示ファイル({CONTINUE_PROMPT_PATH})を読み込み中...")
            continue_prompt = session.load_text_file(CONTINUE_PROMPT_PATH)

            if not continue_prompt:
                print(">> 警告: ファイルが空か、読み込めませんでした。編集して再度実行してください。")
                continue

            # 内容を表示（確認用）
            print(f"--- 指示内容 ---\n{continue_prompt}\n----------------")

            # 画像生成実行（同じ下絵を編集）
            result_image_b64 = await session.run_image_generation(
                continue_prompt,
                input_image_path=input_image_path,
            )

            if result_image_b64:
                # 画像を保存
                await session.save_generated_image(result_image_b64, INPUT_IMAGE_FILE, OUTPUT_DIR)

        except (KeyboardInterrupt, asyncio.CancelledError):
            print("\n終了します。")
            break


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
