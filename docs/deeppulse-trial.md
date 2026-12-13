# DeepPulse 向量召回试用
默认不启用。向量侧车只提供候选记录 ID，不参与“同诊次同时满足”判定，不改写原案、诊次、引用及结果总数。没有外部推理。

## 准备
使用独立 Python 3.12 虚拟环境（另装 NumPy、CPU torch 2.8.0、transformers 4.57.3、tokenizers 0.22.2、safetensors 0.8.0），不要改主项目依赖。从 [已固定 Hugging Face 版本](https://huggingface.co/WangLong213/DeepPulse-Embedding-m3/tree/e9c0cb976139b259a6ab69edefdf4a1977fe3556)下载 `tools/deeppulse_trial.py` 的 `MODEL_MANIFEST` 中五个文件到单独模型目录。加载只用本地文件和标准 Transformers 架构，并检查全部 SHA-256。模型文件约 1.14 GB；运行时为 CPU float32。

## 建索引、启动
示例中 `$PY` 指向独立环境的 Python、`$MODEL` 是上述模型目录、`$CORPUS` 是本机已完整关闭写入并 checkpoint 的医案库、`$TRIAL` 是本机私有工作目录：

```bash
mkdir -p -m 700 "$TRIAL"
"$PY" tools/deeppulse_trial.py build --model-dir "$MODEL" --sqlite "$CORPUS" --output "$TRIAL/index.npz"
"$PY" tools/deeppulse_trial.py serve --model-dir "$MODEL" --index "$TRIAL/index.npz"
```

- 数据库以 immutable/read-only 打开。只读取当前发布版的明确临床列，不读取身份列、原案全文或出处列。不写业务数据库，默认最多处理 12,000 行。没有合适字段的记录会跳过。
- 小样在 build 命令显式加入 `--sample-per-category 15`（每类至多 15 行，确定性取样，**不是全库索引**）；重新创建索引使用新文件或显式 `--replace`。也可用 `--json` 输入 `{"documents":[{"id":1,"text":"合成诊次"}]}` 合成病例；指定 `--release-version` 和 64 位小写十六进制 `--release-checksum`。
- 索引只含向量、整数记录 ID、范围和版本元数据，不保存原句，权限为 0600。向量和 ID 仍应按敏感派生数据保护；不要提交 Git、上传或公开服务。
- 侧车只绑定 `127.0.0.1:8097`。第三方站点无法跨源发送；本机进程仍属于信任边界。请勿用反向代理对外暴露。
- `GET /health` 只返回版本、校验和及是否为部分索引（`partial`）；`POST /search` 要求 JSON `{query,releaseVersion,releaseChecksum,limit}`（limit 1–100），只返回 `{ids:[...]}`。库版本不一致返回 409；请求串行处理，服务端丢弃超预算结果，调用方单独设短超时并继续关键词检索。
