# env.d：環境變數片段

`.env.example` 由這裡的片段合成，不要手改。

## 放法

- 一張票一個片段：`env.d/<票代號>.env`（例：`env.d/ROY-677.env`）。核心設定在 `core.env`。
- 只放變數名與一行說明，**不放值**。值寫在自己的 `.env`（不進 git）。
- 每個變數一行 `NAME=`，正上方一行 `# 說明`。說明裡可以寫預設值。
- 同一個變數名只能出現在一個片段。

```
# 上傳影片的大小上限，MB（預設 200）
GC_UPLOAD_MAX_MB=
```

## 誰重產 `.env.example`

- 各票只新增自己的片段，**不重產** `.env.example`（不然每張票都會改同一個檔、互相衝突）。
- 交付前統一重產一次：`uv run python scripts/gen_env_example.py`。
- 所以 `--check` 不放進 `scripts/verify`。片段格式由 pytest 檢查（`tests/test_gen_env_example.py`），寫了值、少了說明、變數名重複，CI 都會紅。

## 指令

```bash
uv run python scripts/gen_env_example.py          # 重產 .env.example
uv run python scripts/gen_env_example.py --check  # 只比對：0 一致、1 不一致、2 片段格式錯
```
