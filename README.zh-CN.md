# PR Review Queue

[English](README.md) · [示例报告](examples/report.md) · [MIT 许可证](LICENSE)

把你在 GitHub 公开仓库中提交、仍在审的 PR 汇总到一张表。第一次保存当前状态，下次只看新增的评审意见、合并冲突和失败检查。

例如，昨天已有一个合并冲突，今天收到一条新评审，另一条 PR 刚刚构建失败。增量报告会列出新评审和失败检查。原来那处冲突仍可在完整报告中查看。

## 安装与离线试用

需要 Python 3.11 或更高版本。安装后没有第三方 Python 运行时依赖。在项目根目录执行以下命令。

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
pr-review-queue --input examples/after.json --since examples/before.json
```

Windows 用户可在 PowerShell 中用 `.venv\Scripts\Activate.ps1` 激活环境。示例全部使用虚构数据。

## 查询实际 PR

在线查询需要已登录 GitHub.com 的 [GitHub CLI](https://cli.github.com/)。工具只读取数据，不会发评论、修改分支或触发工作流。

```sh
# 首次查看并保存
pr-review-queue --save queue.json

# 下次只看新增变化，成功后更新同一个文件
pr-review-queue --since queue.json --save queue.json

# 离线查看全部记录，含草稿和机器人评论
pr-review-queue --input queue.json --all --include-bots
```

需要保留历史时，给 `--save` 和 `--since` 指定不同文件。读取失败时会保留原文件。快照包含账号名、公开 PR 标题和编号、提交哈希及检查或评论的标识。工具不采集评论正文。请把实际快照放在共享仓库外。

## 如何看结果

- 评审串仍然有效、尚未解决，且最后一条来自他人时，会给出链接。如果作者后来在 PR 总评区留言，会另加标记。回复之前先核对总评是否已覆盖这条意见。
- 如果某位评审者最近一次提交评审时选择了 Comment，且没有行内评论，报告会显示「Standalone review」并链接到这条总评。里面也可能是致谢或你已处理过的意见，回复前请核对原文。
- 检查失败、运行取消、需要人工处理分开显示。没有生成检查记录的工作流可能不会出现。合并状态尚未算出时也不会标记冲突。
- 默认隐藏草稿、机器人评论和没有待看事项的 PR。用 `--all` 显示草稿和空白行，`--include-bots` 显示机器人评论。可重复传入 `--exclude owner/repo` 隐藏其他人已在维护的仓库。这些选项只筛选报告，快照保留全部抓取到的公开 PR。
- 同类多条记录的链接指向第一条。`--json` 可以查看每条记录。给下一次对比用的文件请用 `--save` 保存。
- 增量报告会显示编辑后的最新意见和新提交上的失败检查。搜索结果中消失的 PR 可能已经合并、关闭或不可见，需要回到 GitHub 确认。

仅查询当前账号提交的、未归档公开仓库中的开放 PR。GitHub 搜索可能有延迟。结果超过 1,000 条、数量对不上或翻页期间切换账号时停止，保留原始快照。

在线刷新会写入第 2 版快照，`--input` 和 `--since` 仍支持读取第 1 版。首次与旧快照比较时，会列出此前未记录的独立总评。后续比较只报告新增或编辑过的总评。若还要使用只能读取第 1 版快照的 0.1.0 版工具，请分开保存新旧文件。

正常退出码为 0。加上 `--fail-on-attention` 后，有待看事项时返回 1。参数、输入或请求出错时返回 2。可用 `python -m unittest discover -s tests -v` 离线跑测试。
