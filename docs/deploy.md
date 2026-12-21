# 部署

真用起来（不是开发、不是演示）时，javmem 要怎么摆、谁能碰什么、按时要跑什么。安全上做到哪、删到哪见 [security.md](security.md)，命令和配置的细节见 [development.md](development.md)，两个接口见 [packet-spec.md](packet-spec.md)、[query-api.md](query-api.md)。下面的用户名、目录、身份都是编的，照你的改。

## 1. 一套只放一个主人

- javmem 一套（一个数据目录、一个查询服务、一张主图）只放一个主人的记忆。几位主人就几套：数据目录、配置、主图、系统用户、端口各是各的。
- 一套里面，正式库（`prod`）和测试库（`test`）各是一本账；一个查询身份只对一个库。身份按分区、敏感标记过滤，这是一个主人内部“哪个 Bot 能看什么”，不是几个主人之间的隔离。
- 不要让几套共用 L3 结果库、向量缓存（`--store`、`--vectors` 指到同一处）：结果库按包号认窗口，两家包号一样就混；向量缓存里存着原文的字。
- 主图里放着防串库的标记：一张图只接一个数据目录的一个库，认不出来的一个字不写。一台机器上起第二套主图，要另起一个 Neo4j：拷一份 `deploy/graph-neo4j/compose.yaml`，改掉四处（最上面的 `name`、`container_name`、两个本机端口、数据目录那个环境变量的名字），第二套的 javmem 把 `JAVMEM_GRAPH_NEO4J_URI` 指到新的 bolt 端口、密码另设一个。原来那份 compose 别改：删除演练、回归跑分照它认容器。

## 2. 每个来源一个系统用户

只有来源登记表（`JAVMEM_SOURCES_FILE`）里的来源能投包，收件时核对目录和包头（packet-spec 第 11 节）。这挡得住投错，挡不住故意冒充：要防冒充，每个来源（每个打包方、每个 Bot）用自己的系统用户跑，只能写自己的收件目录。几个打包方跑在同一个系统用户下，谁都能写谁的目录，这时目录分开只防手误。

| 目录 | 谁能写 | 谁能读 |
| --- | --- | --- |
| `inbox/<来源>/` 和它下面的 `.tmp/`（测试的是 `inbox-test/<来源>/`） | 这个来源、javmem | 这个来源、javmem |
| `failed/<来源>/`（收不了的包和回执） | javmem | 这个来源、javmem |
| 数据目录别的地方（账本、原文、结果库、向量） | javmem | javmem |

例子（Linux；每个来源一个用户、一个同名的组，javmem 的用户在这些组里）：

```bash
sudo install -d -o desk-bot -g javmem -m 2770 /srv/javmem/data/inbox/desk-bot /srv/javmem/data/inbox/desk-bot/.tmp
sudo install -d -o javmem -g desk-bot -m 2750 /srv/javmem/data/failed/desk-bot
```

例子（Windows；先在一个试的目录上试；去掉继承以后只剩这里写的几个，管理员、SYSTEM 要的话一起写上）：

```powershell
icacls Q:\javmem-data\inbox\desk-bot /inheritance:r /grant:r "javmem-svc:(OI)(CI)M" "desk-bot-svc:(OI)(CI)M" "SYSTEM:(OI)(CI)F"
icacls Q:\javmem-data\failed\desk-bot /inheritance:r /grant:r "javmem-svc:(OI)(CI)M" "desk-bot-svc:(OI)(CI)RX" "SYSTEM:(OI)(CI)F"
```

新来源接入的几步（先投测试目录、连着 3 天没有失败包再改正式）见 packet-spec 第 11 节。

**加了对话来源，别名表的 Bot 名单要跟着加：** 别名表写了 Bot 名单（`bots`）的，来源登记表里每个对话来源的编号都要在名单里，不然写账一开头就报设置不对、退出码 2（开了判断 C 的，抽取也一样）。`javmem sources add`（第 5 节“新 Bot”）会一起加；手改登记表的，名单要自己加。

**别用 root 跑**（javmem、各个打包方都是）：root 不受文件权限管，上面这张表对它不起作用，归档设成只读也拦不住它改。在容器里跑的也一样，给容器指定一个普通用户。

## 3. 查询服务和身份

- `javmem serve` 走 stdio，不开端口。Bot 的 MCP 客户端起它，身份写在它的环境变量 `JAVMEM_CALLER` 里；一个 Bot 一个进程、一个身份。谁能看什么写在 `JAVMEM_ACCESS_FILE`，每次调用都按最新的算，改了马上生效；身份不认识、配置读不了，一律拒。
- **身份改了名，Bot 那边要跟着改：** 身份配置里的名字就是 Bot 的 `JAVMEM_CALLER`。改了名（比如从按平台起名改成按区起名），还用老名字的 Bot 每一问都答 `unknown_identity`，被拒的日志 `logs/query-denied.log` 里会一天天攒着。要接着用的，在 Bot 的 MCP 配置里把 `JAVMEM_CALLER` 换成新名字；不用了的，把它 MCP 配置里的 javmem 拿掉。
- **信任边界：** stdio 的查询服务跑在 Bot 的系统用户下。Bot 要是改得了自己的 MCP 配置，就能换一个身份；它读得到的数据目录，查询服务读得到，Bot 自己也读得到，绕得过所有过滤。所以现在这一版只防“配错了”，不防“Bot 自己要越权”：只给你信得过的 Bot 用，MCP 配置、身份配置由部署的人写、Bot 改不了。不信得过的 Bot 要等查询服务能跑在 javmem 自己的用户下（走本机的网络连接、每个身份一个令牌），现在没有。
- 返回给 Bot 的实体编号是照名字算的（没加盐），拿到编号的能离线一个个试名字。在上面说的信任边界里 Bot 本来就读得到账本，所以这一版不处理，等查询服务能单独跑在 javmem 的用户下时一起改。
- **点名共享（可选，`javmem share`）：** 要用就在来源登记表里加一条共享用的来源（`share: true`、对话来源、`default_domain: [general]`、`may_carry: []`，见 packet-spec 第 11 节），`domains` 里要有 `general`，建好它的收件目录（`inbox/<来源>/`，测试库是 `inbox-test/<来源>/`，权限照第 2 节：只有 javmem 写）。共享出去的进通用区，身份配置里看 `general` 的都看得到；只看自己区的（同事、群里用的那种）看不到。整本重建时登记表要照旧有它：不然重建收包时它的小包会排队送去抽。换代码时先换、再登记它；要换回不认 `share` 的老代码，先把登记表里这一条拿掉（老代码当它是普通的对话来源，别名表写了 Bot 名单的，写账那道 Bot 名单的检查对不上、写账停下）。
- **明说才放（可选，`javmem outward`）：** 要用就在来源登记表里给每个话题的外格加一条放出来源（`outward: true`、对话来源、`default_domain` 只写那个外格、`may_carry: []`，见 packet-spec 第 11 节），建好它的收件目录；写一份放出名单（例子 `ops/prod-config/outward.example.yaml`），`JAVMEM_OUTWARD_FILE` 指过去；`javmem cycle` 看到这个设置就在收件以后跑 `outward --scan`。对内的机器人说明里加读回那一段。巡检多一种 `outward_config`（放出名单写坏了，放出整段停着），等再确认的、卡住的一条一个编号、能标看过了：照巡检种类办事的程序要认得它们。身份配置里看外格的对外机器人，`sensitive` 里写上 `from-private`（主人亲自再确认、从 `private` 放出去的那几句带这个记号，不写的看不到；它只在放出来源的包上，别的区里没有）。Wake 打包程序按员工编号认管理人那一版装上以前，放出名单里不写 `managers`、`manager_sources`（现在只写钉钉显示名，同名的人能冒充）。账本升到 31 版：换代码以前留一份账本拷贝，换版以前不拿新代码碰正式账本。要换回不认 `outward` 的老代码，先把登记表里这几条、`JAVMEM_OUTWARD_FILE` 拿掉（老代码当它们是普通的对话来源，写账那道 Bot 名单的检查对不上、写账停下），老代码也打不开 31 版的账本，要用换以前的拷贝。

## 4. 正式要设的：主人的名字、抽取用哪一套

`JAVMEM_OWNER_FILE` 指一份 YAML：`names: [中文名, 英文名]`。抽取时模型有时直接写主人的名字，写账时照这份挂到“主人”上；不设的话，这些事实会挂到一个同名的人身上。真实的配置都放仓库外。

**抽取用哪一套：** 什么都不配的话，提示词是 `l3-v17`，判断 C 和认人认事都关着：这是为了老的数据目录照旧对得上，不是量过的配法。正式照量过的两套挑一套：

| 模型（`JAVMEM_LLM_MODEL`） | 提示词（`JAVMEM_L3_PROMPT`） | 判断 C（`JAVMEM_JUDGE_MODE`） |
| --- | --- | --- |
| `gpt-6.1-sol` | `l3-v20` | `local+llm`：本机先判，拿不准的交给这个模型 |
| `gpt-6-luna` | `l3-v21` | `local`：只问本机 |

- 判断 C、认人认事要本机有一个模型（llama.cpp 的 OpenAI 兼容接口），`JAVMEM_JUDGE_URL`、`JAVMEM_PRE_B_URL` 指它；有就都开，没有就都不开。
- `l3-v22` 到 `l3-v25` 是试验的版本，正式不用；包外面的提示词（`JAVMEM_L3_PROMPT_FILE`）正式库不认，只给测试库试。
- 用 `gpt-6.1-sol` 的，等回复的超时（`JAVMEM_LLM_READ_TIMEOUT_SECONDS`）给长一点，比如 900 秒。
- 换一套、换提示词，以前抽的要整本重抽（花钱）：先在测试库上量过再换。
- 这几样都写进启动脚本读的设置文件（第 5 节），按时跑的一轮、手动跑的命令照的是同一份。

## 5. 按时要跑的

javmem 带了两条命令：`javmem cycle` 跑一轮（收件、抽取、写账、同步主图，每回封顶），`javmem schedule` 照一份单子（`schedule.yaml`）把它和下面这几样注册成这台电脑的计划任务。注册只在部署的人自己跑 `install --yes` 的那一下，javmem 不会自己去装。

| 多久 | 跑什么 | 单子里叫 | 做什么 |
| --- | --- | --- | --- |
| 打包方投了包以后（比如每天两回） | `javmem cycle --library prod --budget <这一回最多多少 token>` | `round` | （仓库外转包的小帮手、）收件、抽取（调模型，花钱）、写账、同步主图；封顶、到点停下的，剩下的下一回接着抽 |
| 每天 | `javmem review --library prod --remind` | `remind` | 待确认的数量提醒；建了 30 天还没人管的先关掉 |
| 每天 | `javmem patrol --json` | `patrol` | 巡检：太久没收包、待确认太多、磁盘快满、主图落后、备份太久没成功这类，有情况就提醒 |
| 每天 | `javmem backup --to <暂存目录> --push <推异地的程序>` | `backup` | 备份（第 9 节） |
| 每周 | `javmem versions --check --only probes,served,models` | `versions` | 服务商实际给的模型、探针的回答有没有变（先存过基准，第 7 节） |
| 登录时 | `javmem graph up --library prod --compose <主图的 compose 文件>` | `graph-up` | 等 Docker 起来、起主图、核一遍是这本账的图（第 8 节） |
| 每月（人在的时候） | `javmem restore-check`（恢复演练）、`javmem drill delete`（删除演练，在拷贝上做） | 不注册，手动 | 备份恢复得回来、撤回删得干净 |
| 换提示词、换模型的时候 | `javmem drill poison`（投毒演练）、`javmem regress`（自己的套件） | 不注册，手动 | 夹带指令的包不起作用；分数不降 |

**一轮怎么封顶：** 每回用一个新的记账标签（`cycle-库-日子-时分秒`），`--budget` 就是这一回最多用多少；`--day-budget` 是今天所有一轮一共最多用多少（按时跑的、手动多跑几回的都算，照每一笔记账的时刻算日子）。本机模型、向量服务的调用另记标签，不算进去。一个数据目录用一本 token 账（`JAVMEM_TOKEN_LEDGER` 不设就是这样）：几个数据目录共用一本的，“今天用了多少”会算不准（各自算一遍今天还剩多少，加起来能超每天的封顶），同一秒、同一个库起的两轮，标签也会一样。一轮在调模型当中被强停（注销、关机、到点被停）、崩了、记不上账的，在途的那几次钱照样花了：下一回按它这一回最多能花的，算进它可能还在跑、还在花钱的每一天（跨了零点的，两天都算；宁多不少），说一句“上一回没收尾”，算有要看的。下一回来的时候那一回已经不在跑了（一轮的锁、结果库的锁都空着），就只算到那时候。手动跑 `javmem cycle` 也一样：`--max-minutes` 最多 720、`--before-minutes` 最多 240，和单子一样。请求发出去了却没拿到回复的（断网、回复中途断了）、接口没给用量的，钱可能花了也可能没花，记账照最坏算（输入的估计加一次最多能输出的），封顶照旧连它一起算；一轮最后那一行和 `logs/cycle-status.json`（`estimated`）单列其中照最坏估的有多少：真花的在“用了的减去它”和“用了的”之间。抽不完的不用另记：排着队的包、还没结果的窗口下一回接着抽，存过的窗口不再调。同一个库连着 4 回都封顶停下还欠着，算有要看的，会说清是哪个数太紧（每回的封顶、每天的封顶，还是每回的时间）。模型那边连着出错停下的报 4（断网一阵的不算：一个窗口出了网络错，等 15 秒、30 秒、1 分钟、2 分钟、2 分钟再试，几分钟以内回来的照样抽成）；这一回调了却没抽成的窗口（拒答、格式错这类）、收件拒收的包，算有要看的。主图要整张同步时只提醒，不在一轮里跑（可能要几个小时）。退出码和 javmem 别的命令一个意思：0 做完了（封顶停下、下一回接着的也是 0）；1 有要看的；2 设置不对；3 别的在跑、还没花钱就让开了（按时跑的隔一会儿整轮再试）；4 模型、向量服务调不通；5 跑到一半出错。抽过了以后写账才被占着的，不退出 3：一轮自己隔一会儿再试，到这一轮的时限还写不上就报 1（抽出来的存着，下一回接着写），不会整轮重跑、多花一份封顶。

**收件之前的小帮手**（单子上 round 那一条写着 `before`）**：** 参数是数据目录，拿不到 `JAVMEM_*`，到点（`before_minutes`）连它底下的子进程一起停，出错了这一轮照样往下收件。`.py` 交给跑 javmem 那份 Python，`.ps1` 交给 PowerShell（系统目录底下那一份），别的直接交给系统起：`.bat`、`.cmd` 会经过 cmd.exe，路径里有 `&`、`%` 这类字符的会被它另外解释（`%名字%` 换成环境变量的值，`&` 后面的当成另一条命令），用这两种就让数据目录、它自己的路径里没有这些字符，或者换成 `.py`、`.ps1`、`.exe`。到点被停时它要是正写着收件目录里的包，紧接着的收件会把写了一半的当坏包拒收（进 `failed/`，不丢，一轮报拒收了）：小帮手要先写成临时名（照 packet-spec 第 8 节，先写进来源目录底下 `.tmp/`），写完再改名移进来源目录。按时跑的一轮让开了、`schedule run` 隔一会儿整轮再试的那几回，小帮手刚跑成了的（4 个小时以内）不再跑，没跑成的照样再跑；手动跑的一轮照跑小帮手。头一回照样可能正赶上备份拷收件目录，所以先写临时名再改名照旧要做。

**1.2 的来源每天怎么进来：** 打包方出的是 1.2 的包（`javmem convert-1.2` 转）的，不能每天把新来的几个直接转了投：转换器一回只看一批，包号只在同一批里避开重名，“接着上一包”（`continues`）也只认同一批里的，分几回转会撞号、丢上文。要一个小帮手挂在 round 的 `before` 上，每一回做这几样：把新包连同它的上一包拷进暂存一起转（一个包一个目录的，拷的时候摊平，附件照 `--attachments` 给）；只投新包转出来的那几个（照上面先写临时名再改名）；记下转过哪些。上一包这一回转出来的包号、内容和当初投的不一样的，新包号和账本里已经有的撞了的，都不投、报出来。没有规则的流照下面“新 Bot”记进单子。转换器的规矩见开发说明“1.2 转换器”。

**新 Bot：** 小帮手看到转换配置里没有规则的流（新 Bot），不转、不收，用 `javmem.newbot.note_pending` 记进数据目录的 `logs/sources-pending.json`，连同它用的转换配置（`.py` 的小帮手由跑 javmem 那份 Python 起，`import` 得到）；巡检报 `source_pending`。人先从启动脚本跑 `javmem sources add 流的编号 --bot 名字`（转换配置照单子上记着的；新格式、不用转的加 `--no-convert`），看拟好的区、来源登记、转换规则、身份、Bot 名单，还有新 Bot 用哪个身份、能看什么；点头了再跑一遍加 `--yes --confirm 打出来的指纹` 写进配置（只打出来时就先在临时目录里读一遍，读不通的不给指纹；写的时候旁边留原样的拷贝，换上以前再核一遍没人改过，中途出事倒着换回原样）。新 Bot 默认只看自己的区和 `general`、不带敏感标记，要多看的人另改；名字撞上已有的区、身份的，它不自动拟，叫人 `--zone` 明说。已经登记过的 Bot 换了个平台（同一个 Bot 的新流），加 `--same-as 它那一条已登记的来源编号` 明说：进它的区、用它的身份；那个身份看得宽的（看全部的、带敏感标记的），只有这样明说了才借，打出来的第二行醒目地写着。进已有的区的，新规则照这个区原来的规则整包打的打，新来源照原来的来源能带的给；新 Bot 用的身份看不到新规则整包打的标记的，它不拟（不然新 Bot 自己的包它也看不到），要先改身份配置。先留好了区和身份、还没有来源的，它不另开新区，列出留好的区，叫人 `--zone` 选。见开发说明“新 Bot”。

**启动脚本：** 计划任务不直接跑 javmem，跑部署的人写的一个启动脚本：它把设置（数据目录、配置文件、模型那几样）和密钥读进进程，再跑 javmem，参数照传，退出码交回去。密钥不写进单子、不写进任务的命令行（`install` 会核：命令行里出现了哪个密钥的值就拒装）。例子（Windows，路径是编的）：

```powershell
# Q:\javmem\bin\javmem-run.ps1
$ErrorActionPreference = 'Stop'
foreach ($name in (Get-Item 'HKCU:\Environment').GetValueNames()) {   # 用户级的 JAVMEM_*（密钥在这里）读进进程
    if ($name -like 'JAVMEM_*') { Set-Item "Env:$name" ([Environment]::GetEnvironmentVariable($name, 'User')) }
}
Remove-Item Env:JAVMEM_LLM_SERVICE_TIER -ErrorAction SilentlyContinue   # 用户级配了 flex 的（开发、整本重抽图便宜），按时跑的照旧走标准价
. 'Q:\javmem\config\settings.ps1'     # 不带密钥的设置：数据目录、配置文件、模型那几样
& 'Q:\javmem\app\.venv\Scripts\javmem.exe' @args
exit $LASTEXITCODE
```

**装（Windows）：** 都从启动脚本跑（要数据目录：日志、状态放在数据目录的 `logs/schedule/`）。

```powershell
Q:\javmem\bin\javmem-run.ps1 schedule example --out Q:\javmem\config\schedule.yaml   # 一份带说明的样子，照你的改
Q:\javmem\bin\javmem-run.ps1 schedule install --file Q:\javmem\config\schedule.yaml          # 只打出来：装哪几条、几点、整行命令
Q:\javmem\bin\javmem-run.ps1 schedule install --file Q:\javmem\config\schedule.yaml --check  # 请任务计划程序只核写法、不注册
Q:\javmem\bin\javmem-run.ps1 schedule install --file Q:\javmem\config\schedule.yaml --yes    # 真装
Q:\javmem\bin\javmem-run.ps1 schedule start --name patrol                                    # 马上跑一回巡检，验一下
Q:\javmem\bin\javmem-run.ps1 schedule status                                                 # 每一条按没按时跑、跑成了没有
```

- **装成什么样：** 任务计划程序里 `\javmem\` 底下（单子里 `folder` 改得了）一条任务一个名字（`round` 一条两个时间）；跑 `install` 的那个账户、“只在用户登录时运行”、普通权限；不存密码，装的时候不要管理员。代价是只在这个账户登录着的时候跑：重启以后没登录就都不跑，登录以后错过的那一回补跑一次。`backup`、`round` 的优先级是普通（4，和手动跑一样），别的是后台（7）；以前装的这两条也是 7，再 `install --yes` 一遍就换过来。
- **不弹窗口：** 正式那份 Python 旁边有 `pythonw.exe` 的，由它不开窗口地起启动脚本；启动脚本自己出错（javmem 根本没起来）时打的字记进 `logs/schedule/<名字>/launcher.log`。PowerShell、taskkill 都照系统目录写全路径，不照名字去找。
- **路径里不能带 `%`：** 启动脚本、数据目录、单子里写的路径、正式那份 Python（pythonw）所在的目录都不能带：任务计划程序跑的时候会把 `%名字%` 换成环境变量的值，跑起来就成了别的路径。带了就拒装（`install` 报 2，说是哪一个）。
- **同一条不会两个一起跑**；错过的（关机、睡着）登录以后补跑一回；不叫醒电脑；到了时限连它底下的子进程一起停。一轮、备份撞上了（比如电脑夜里关着，登录时两条一起补跑），让开的那一条隔一会儿再试：一轮等得过一整个备份，备份等得过一整轮。时限照这个加长（`install` 打出来的“时限”后面写着一共最多多久），所以任务计划程序里看到的时限比单子里写的长，是对的。
- **只动自己装的：** 每条在“来源”写着 `javmem-schedule` 和这个数据目录的指纹；同一个文件夹里别的任务、别的数据目录装的 javmem 一律不碰，同名（不分大小写）却不是这个数据目录装的拒装。改了单子再 `install --yes` 一遍就照新的换掉（单子里的 `folder` 换了的，先 `schedule remove --yes` 拿掉原来的）；`schedule remove --yes` 拿掉。`remove`、`status`、`start` 给了 `--folder`，要写成 `\javmem\` 这样（和单子里一样），不对的报 2。启动脚本要 `.ps1` 或 `.exe`。
- **数据目录换了地方：** 装了什么记在 `logs/schedule/installed.json`（数据目录底下），它跟着数据目录走、跟着备份走。照第 9 节恢复到新目录、搬走了的，`install --yes` 照它认出原来装的那几条，照这边的换掉：要原来那个数据目录所在的盘还在、它的上一层也还在，原来那个数据目录不在了，或者还在、可里头账本、归档、收件目录、结果库一样都没有了（空目录，或者只剩 `logs\schedule`）；`status` 会先说一句“确定原来那份不用了，再 install”。原来那个数据目录还在的（演练、拷了一份），`install` 拒装、`remove` 也拒绝动手，都报 2、一条不动（`remove` 连这边自己装的也不拿，`installed.json` 不清），说先 `schedule remove --log-dir <原来的数据目录>\logs\schedule --yes` 拿掉那边的，照做再装。原来那个还在用、只是 `installed.json` 没了（那边 `logs\schedule`、`logs` 被人清了），也当它是拷来的，一样报 2、一条不动，说确定原来那份不用了的，到原来那边跑 `schedule remove --yes`（见下面）。原来那边找不到的（盘不在：U 盘拔了、网络盘断了；盘没准备好；上一层不在；读不了；数据目录是个指到外接盘的联接、那块盘拔了），认不出是搬走了还是一时没接上，不当成搬走：那几条还在任务计划程序里的，`install`、`remove`、`start` 报 2、一条不动，`status` 多报一条要看的（退出码 1）。接上再来；确定是搬走了的，照下面先拿掉原来那几条，再回这边 `install`（拿掉以后照新装）。原来那个连上一层一起没了的（恢复到别处、把原来的整个文件夹删了），也是这样。同名、又认不出是哪一份装的，先看是不是这个数据目录换地方以前装的（拒装那一句会说那几条的日志写在哪）。`installed.json` 被手改过、拷错了（记着的来源、文件夹写法不对），这几条命令都报 2、一条不动。上面认搬过来、拷来的那一套在额外那一份里（见 development.md 开头“两半”），只装正式库那份时认不出：`installed.json` 记着的是别处装的，一律当别处装的、一条不碰（那几条还在的话，`install`、`remove`、`start` 报 2，`status` 多报一条，都说是哪个数据目录装的）；确定原来那份不用了，照下面拿掉原来那几条（从这边 `remove --log-dir` 那一种，或者手动删），再 `install`。
- **拿掉原来装的那几条**（确定原来那一份不用了的时候），三种办法，挑一种：
  - 原来那边接得上的时候，在原来那边跑：`JAVMEM_DATA_DIR` 指着原来那一份（照常从它的启动脚本跑），`schedule remove --yes`；单子里换过文件夹（`folder`）的，加 `--folder <文件夹>`（原来那边没有 `installed.json`，不写就照默认 `\javmem\` 去找）。原来那边 `installed.json` 还在的，在哪儿跑 `schedule remove --log-dir <原来的数据目录>\logs\schedule --yes` 也行；它没了，`--log-dir` 这个办法就用不了（认不出是哪一份装的，报 2）；
  - 从这边跑 `schedule remove --log-dir <这个数据目录>\logs\schedule --yes`：给了 `--log-dir`，就只照那个目录底下 `installed.json` 记着的来源认，拿掉的正是原来那几条。拷了一份、原来那边还要用的，别这样拿，会把它正在用的拿掉；
  - 在任务计划程序里手动删：打开任务计划程序，左边“任务计划程序库”底下找到 `javmem` 文件夹，选中那几条（`round`、`patrol` 这些），删除。删之前看一眼“操作”那一栏，参数写着原来那边的日志目录（`--log-dir <原来的数据目录>\logs\schedule`）才删，别的数据目录装的、向量服务那一条别碰。
- **日志和状态：** 每条一天一个日志 `logs/schedule/<名字>/<日子>.log`（留 180 天），巡检的 JSON 另存一份；到期只删 `<日子>.log`、`<日子-时分秒>.json` 这两种名字，别的不删，这一条的目录是链接、联接的不清；`logs/schedule/status.json` 记每条上一回几点开始、几点完、退出码、日志在哪；`javmem schedule status --json` 再加上任务计划程序记的（装没装、停没停用、上一回结果、下一回几点）。外面的巡检读这两样就知道有没有按时跑、跑成了没有。撞上了让开的那一回照实说（试了几回、等了多久）：按时起了、让开了的，不算没按时跑。别的账户看不到这个账户的计划任务，只读得到 javmem 自己记的那一半。

**Linux、macOS：** `javmem schedule install --file schedule.yaml` 打出要贴进 `crontab -e` 的几行（夹在 `# BEGIN javmem schedule`、`# END javmem schedule` 中间；登录时那一条写成 `@reboot`）。这一版不自己改 crontab，`--yes` 只说一句。打这几行的在额外那一份里：只装正式库那份时 `install` 报 2。启动脚本照样要：密钥从那个用户自己的地方读（比如只有他读得了的文件），不写进 crontab。macOS 上 cron 读有些目录要“完全磁盘访问”，也可以照这几行写成 launchd 的任务（`StartCalendarInterval`，登录时的 `RunAtLoad`）。`schedule run`、`schedule status`（只有 javmem 自己记的那一半）照样能用。

## 6. Windows 上读附件

附件里的 PDF、Excel、Word 在子进程里读，到点就停（一个文件 60 秒），每个子进程最多用 2 GB 内存，防做坏的压缩文件把内存吃光：Linux、macOS 上子进程自己限，Windows 上 javmem 起来以后把它放进一个作业对象限，不用另外配。javmem 自己要是已经跑在一个不让嵌套的作业对象里（少见），放不进去就照旧读、日志里记一行警告。

## 7. 升级

- 所有 javmem 的进程一起停、一起换、一起起：新代码一打开账本就升账本的版本，还开着的旧查询服务以后都报 `unavailable`。
- Bot 起的查询服务（`javmem serve`）也算：账本版本没变的升级，旧的查询服务照样答得了，可问答日志的锁、撤回时清问答日志的做法可能跟着版本变，新旧两版互相挡不住。所以连它们一起停、一起换，换完以前别撤回、别彻底删除。
- 升级以后存一次版本基准：`javmem versions --save`（存进数据目录的 `logs/versions-baseline.json`）。没存的话巡检每回都说少一样没查。
- 抽取、写账的规则升了版，巡检报 `rules_mixed`（账本里几版规则混着写）：当晚整本重建（不调模型，拿结果库重写，见开发说明）。
- 整本重建用一条命令：先 `javmem backup --to <暂存目录>` 拍一份快照，再用新代码 `javmem rebuild --from <暂存目录> --to <新目录> --budget <最多花多少 token>`。它把快照里的原包重新收、抽、写进新目录，撤回记录、冻结和你定过的待确认带过去，抽取结果存着的不再调模型；先加 `--dry-run` 看要调几个窗口。建好的新目录还没在用：确认过了再换上去，主图照“换了一本账”整张同步（见第 8 节）。
- 升级前后各跑一遍 `javmem regress`（拿你自己的套件），分数不降才留。

## 8. 主图（Neo4j，可选）

- 用的是 Neo4j 5.26 社区版，`deploy/graph-neo4j/compose.yaml` 钉着镜像的指纹，只用本机已有的镜像、不自己去拉。先照指纹拉一次：

  ```bash
  docker pull public.ecr.aws/docker/library/neo4j:5.26-community@sha256:eaee4488d580749ce332bd028f5be3917edf91f562d76c5443a51c08ec347b1f
  ```

- 起：设好 `JAVMEM_GRAPH_NEO4J_DATA`（仓库外的数据目录），`docker compose -f deploy/graph-neo4j/compose.yaml up -d`。端口只绑本机。第一次起来是默认账号，`javmem graph init --library prod` 用 bolt 改成 `JAVMEM_GRAPH_NEO4J_PASSWORD` 里的密码（密码只放环境变量）。使用数据的上报在 compose 里关着。测试、演练用完就停；正式的主图一直开着，见下面那一条。
- **地址只认本机的：** `JAVMEM_GRAPH_NEO4J_URI`、`JAVMEM_GRAPH_TEST_NEO4J_URI` 要写成 `bolt://127.0.0.1:端口` 这样（`localhost`、`::1` 也行），别的机器、别的容器的名字一律不连。Neo4j 放在另一个容器里的，两种办法：把端口映射到本机、只绑 127.0.0.1（compose 里就是这样）；或者让它和跑 javmem 的容器共用网络空间（`docker run --network container:<javmem 的容器> …`，不给端口），javmem 那边照样写 `bolt://127.0.0.1:7687`。
- **拿演示的数据试主图：** 演示的账本用的是假向量，`javmem graph sync`、`javmem graph check` 都要带 `--fake-embeddings`（测试库：`--library test`，图的地址、密码写在 `JAVMEM_GRAPH_TEST_NEO4J_URI`、`JAVMEM_GRAPH_TEST_NEO4J_PASSWORD`）。不带的话，同步报“关系的向量欠着”，核对报“两边不一样”。
- 内存：compose 里给的是堆 1G、页缓存 512M、容器上限 4G，几万条事实够用。
- 主图是账本的投影，坏了不用恢复，从账本整张重建；所以不备份主图。
- **正式的主图一直开着：** compose 照旧“用完就停、不设开机自启”（测试、删除演练也照它认容器），登录时由计划任务 `graph-up`（`javmem graph up --library prod --compose deploy/graph-neo4j/compose.yaml`，第 5 节）等 Docker 起来，容器没开就照 compose 起，再连上核一遍是这本账的图。Docker Desktop 没设“登录时启动”的，给 `--docker-desktop <它的程序>`，等不到 Docker 就把它打开。容器正开着、挂的却不是这本账的图目录（有人在用测试图），不去动它。
  - `--compose` 只认 `deploy/graph-neo4j/compose.yaml` 那一份：拷到别处也行，容器名、图目录那个环境变量的名字不能改；也别在顶上加 `include`，`extends` 也别带 `file`（带进来、接过来的那一份核不到，会一起起）。给错了（测试图、体检库、别的项目那一份）报 2，什么都不起；`schedule install` 读单子时也照这个核。第 1 节那样改过名字的第二套主图，`graph up` 不认：那一套的主图要自己起。
  - `graph up` 这一回自己起的容器，后面没核成（挂的目录不对、端口一直不通、标记或密码不对这类），会停掉（容器还在，日志看得到），下一次登录（或者手动 `javmem graph up`）再起；端口通了、图还在起的留着，让它起完。原来就开着的不碰。
  - docker 要列在 PATH 上，而且那一项写的是全路径（Docker Desktop 装的时候加进去的那一项就是）：只找 `docker.exe`，不找当前目录、不找相对的那几项；找不到的当 Docker 没回话。
- 彻底删除以后，社区版的存储文件、事务日志里可能还留着删掉的东西：要干净就换一张新图（停容器、删它的数据目录、重起、`graph init`、整张同步）。

## 9. 备份和恢复

- `javmem backup --to <暂存目录> --push <推异地的程序>`：拿锁，SQLite 照在线备份拷，归档、配置照内容拷，记一份带 sha256 的清单，再交给你的程序去加密、推到另一台机器或另一块盘、留几份。暂存目录要在仓库外、不在数据目录里。
- 推异地的程序你自己定。比如 restic：`restic -r <备份仓库> backup <暂存目录>`，密码用 restic 的 `--password-command` 取，不写明文。
- 推送程序要是测试、演练也在用，正式库另拷一份、另配一个仓库：删旧的、恢复时取“最近一份”，一般照机器名和标签分组，不看是哪个暂存目录；共用一个仓库，会把正式和测试的当成同一串（删旧的删掉正式的，恢复取到测试的）。推送程序和它用的东西（restic、取密码的脚本）都放进正式的目录，别留在测试数据里：清测试数据会把正式备份弄坏。Windows 上 `--password-command` 里的路径写正斜杠（`Q:/javmem/bin/get-password.ps1`）：restic 自己拆这条命令，反斜杠可能被当成转义。
- 给计划任务用的密码文件放在部署目录这种计划任务看得到的地方，命令里写绝对路径（比如取密码的脚本加 `-Path Q:/javmem/bin/backup-password.dpapi`），别靠 `%APPDATA%` 这种按用户算的默认路径。Windows 上从打包安装（MSIX）的桌面程序里起的进程，包括它开的终端、它起的脚本，写进 `%APPDATA%`、`%LOCALAPPDATA%` 的文件，会被系统转存到只归那个程序用的一份里。在那个程序里试，一切正常；计划任务和别的程序却都看不到。设密码的脚本也别从那种程序里起。改了备份的密码，部署目录里那一份要重新生成。
- 恢复：从异地取回一份，`javmem restore-check --from <取回来的> --to <新目录> --withdrawals <最新的撤回清单>`：核清单、恢复、照撤回清单再删一遍、和备份时的巡检比；过了再把 `JAVMEM_DATA_DIR` 指过去，主图照第 8 节换一张新图、整张同步。装过按时跑的，再从启动脚本跑一遍 `schedule install --file <单子> --yes`：原来那个数据目录不在了、它的上一层还在的，它认出原来那几条、照新的换掉；原来那个还在的（还在用的也算，就算那边 `logs` 被清了、`installed.json` 没了），照它说的先拿掉那边的；原来那个连上一层一起没了、所在的盘不在的，它说原来那边找不到、拒装，照第 5 节“拿掉原来装的那几条”先拿掉再装。
- 彻底删除和旧备份：删掉的东西在旧备份里还在。恢复时会照撤回清单再删一遍；旧备份到期才真没了；真要“今天就删干净”，手动删掉那天以前的备份（历史版本也就没了）。
- 每月做一次恢复演练，接着在恢复出来的那一份上做删除演练。

## 10. 什么会发到外面

- 抽取（L3）、模型复核，开了的话还有关系的判断、软变化判定，会把窗口里的原文发给你配的模型。包头写 `privacy: private` 的包不发；没配本机的模型，它只进原文层、不抽取。
- 事实的文字会发给你配的向量服务（可以是本机的）。
- `javmem quiz`（可选，你自己跑的时候）：题、标准答案、照题查到的条目（打过码；private 的包里的不发）发给你配的模型。
- 发出去的内容归模型服务商的条款管（留多久、拿不拿去训练）：javmem 删不到那边。
- javmem 自己不往外报使用数据；compose 里 Neo4j 的上报关着；Graphiti 支线（可选）的统计关着，只连本机。
