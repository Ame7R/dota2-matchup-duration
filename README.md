# Dota 2 对位胜率按时长分段

这是一个只依赖 Python 3 标准库的命令行小工具：指定两个 Dota 2 英雄，统计他们**分属对立双方**的公开比赛，并按**比赛结束时的时长**分段，输出第一个英雄的场次、胜场和胜率。

默认只统计 **All Draft**（`game_mode = 22`）的比赛。Turbo（加速模式，`game_mode = 23`）和其他模式不会和 All Draft 混在同一组分段里。

数据来自 OpenDota 公开接口，不需要 API key。

## 运行方式

在项目目录执行：

```bash
python3 matchup_duration.py "Medusa" "Phantom Assassin"
```

可选参数 `--days` 用来指定统计最近多少天内**开始**的比赛，默认值为 `7`：

```bash
python3 matchup_duration.py "Medusa" "Phantom Assassin" --days 3
```

默认只统计 All Draft（`game_mode = 22`），输出中会写明“当前只统计 All Draft（game_mode = 22）”。如果要查看其他模式，可以用 `--game-mode` 指定单个模式编号，仍然只统计该模式，不会混合多个模式；不传该参数时默认仍是 `22`：

```bash
python3 matchup_duration.py "Medusa" "Phantom Assassin" --game-mode 23
```

例如 `23` 是 Turbo（加速模式）。`--game-mode` 必须是正整数。

英雄参数支持：

- OpenDota 的英文 `localized_name`，不区分大小写，例如 `Medusa`、`phantom assassin`。
- 英雄数字 ID，例如 `94`、`44`。

输出的胜率始终是**第一个英雄**的胜率。例如上面的命令中，输出的是 Medusa 的胜率。

## 对位定义

只有当英雄 A 和英雄 B 分别位于天辉（Radiant）和夜魇（Dire）两侧时，这场比赛才计入统计，包括两种站位：

- 英雄 A 在天辉，英雄 B 在夜魇；
- 英雄 A 在夜魇，英雄 B 在天辉。

如果两个英雄在同一方，或者某一方没有出现指定英雄，该场比赛不计入。统计的时间范围按比赛的 `start_time`（开始时间）筛选，并且只保留所选游戏模式的比赛（默认 All Draft，`game_mode = 22`），只查询指定时间窗内的 `public_matches` 记录。

## 时长口径与分段

**这里的时长是比赛结束时的长度，不是打到某一分钟时的局势。** 每个分段只根据整场比赛结束时的 `duration`（单位：秒）归类，统计的是整场比赛的最终胜负：

| 分段 | 条件 |
| --- | --- |
| 20 分钟以下 | `duration < 1200` |
| 20 到 30 分钟 | `1200 <= duration < 1800` |
| 30 到 40 分钟 | `1800 <= duration < 2400` |
| 40 分钟以上 | `duration >= 2400` |

某个分段没有比赛时，该分段胜率显示为“无样本”，不会发生除零。总场次为 0 时，总胜率也显示为“无样本”。

## 数据来源与实现说明

- 英雄列表：`https://api.opendota.com/api/constants/heroes`
- 比赛数据：`https://api.opendota.com/api/explorer` 查询 `public_matches`
- 查询会同时带上时间范围、`game_mode`（默认 `22`）和英雄 ID 条件，并分两个站位方向用 `UNION ALL` 合并，避免扫描整张表。
- 请求带有浏览器 `User-Agent`（以 `Mozilla/5.0` 开头）。
- 只使用 Python 标准库。

`public_matches` 是 OpenDota 的公开比赛样本表，不等同于所有 Dota 2 比赛；接口数据也会随时间变化，因此不同时间运行得到的场次和胜率可能不同。

## 错误处理

工具会用简体中文提示错误，并且不打印 Python 堆栈。未知英雄、两个英雄相同、命令行参数错误会以非 0 退出码结束；网络失败或 OpenDota 接口返回异常时也会给出中文错误并返回非 0。

## 测试

测试使用固定样例和 mock，不访问外网。在项目目录执行：

```bash
python3 -m unittest discover -s tests -v
```

测试覆盖时长分段边界、胜负判断、同边排除、空分段显示、默认只统计 All Draft（`game_mode = 22`）、指定其他模式、未知英雄、相同英雄、网络失败和接口异常等场景。

## 示例输出

实际运行一次并保存的输出见 `sample_output.txt`。该文件记录的是运行时的真实查询结果，时间和数值会随数据更新变化。
