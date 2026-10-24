# eol-rehearsal 中文说明

用真实 Git 测量已提交快照在四种换行配置下的检出字节，再在隔离索引中执行
`git add --renormalize --all`，检查重新规范化是否改变原始 blob。
源仓库的工作区、索引和配置不修改。需要 Python 3.11 以上及 Git 2.43 以上，无 Python 第三方运行时依赖。

在虚拟环境安装后：

```sh
python -m pip install .
python examples/demo.py
eol-rehearsal /path/to/repo --ref HEAD --format json
```

明确的 Windows/macOS/Linux 虚拟环境命令见 [英文 README](README.md)。
示例创建真实临时 Git 仓库，先测出配置差异，再提交固定 LF 的属性，使门禁通过。

默认比较 `lf`、`crlf`、`autocrlf`、`input` 四种配置。根目录及嵌套 `.gitattributes`
由 Git 解析，支持原生 working-tree-encoding 转换。只读取已提交快照，未提交的属性和
文件内容不参与测量；这些配置不会模拟其他操作系统或其他 Git 版本。

默认 `--fail-on any` 在配置间字节不同、重新规范化改变 blob 或测量不完整时返回 1。
如果允许正常的换行差异，可选 `--fail-on roundtrip`；`--fail-on none` 仍会拒绝不完整的测量。
返回 0 为选定门禁通过，2 为输入不支持或工具错误。Git 即使返回 0，也可能报告编码转换错误，
本工具会把这类诊断视为测量失败。报告的 CR/LF 统计是原始字节模式，不是解码后的文本行数。

默认上限为 2,000 个普通文件、64 MiB 总 blob、16 MiB 单 blob。仅支持普通文件，
不支持软链接、子模块、外部 filter、非 UTF-8 路径或大小写/Unicode 冲突。
工具不是不可信 Git 配置或超大仓库的资源沙箱，应使用维护中的 Git 和可信本地克隆。
不运行 hook，不自动 fetch。临时副本正常结束后清理；强制中止可能留下系统临时目录，
报告含相对文件名、属性和哈希，分享前需检查。

卸载用 `python -m pip uninstall eol-rehearsal`。源码为 MIT，Git 独立安装且不随包分发。
