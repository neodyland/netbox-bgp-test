# NetBox BGP 練習台 (Containerlab + VyOS + Ansible + netbox-bgp)

NetBox を「BGP ピアの唯一の情報源 (Source of Truth)」として、
**NetBox でピアを追加・変更・削除 → Ansible を実行 → VyOS に反映** までを
手を動かして練習するためのラボです。

```
                     ┌────────────────────────────────────────────┐
                     │                  Linux ホスト               │
                     │                                            │
  make sync ────────▶│  Ansible                                   │
                     │   1. NetBox API で router / peer を取得     │
                     │   2. Jinja2 で VyOS の set コマンドを生成   │
                     │   3. SSH で VyOS に投入 (vyos_config)       │
                     │                                            │
                     │  NetBox :8000                              │
                     │   ├─ Device r1/r2/r3                       │
                     │   │   config_context = ASN, router-id       │
                     │   └─ BGP Session (netbox-bgp)               │
                     │       local/remote address, AS, status     │
                     │                                            │
                     │  containerlab                              │
                     │       r1 (AS65001) ── r2 (AS65002)         │
                     │          \               /                 │
                     │           r3 (AS65003)                     │
                     │       10.0.12.0/30, 10.0.13.0/30,          │
                     │       10.0.23.0/30 のフルメッシュ eBGP      │
                     └────────────────────────────────────────────┘
```

## 構成

| コンポーネント | バージョン | 役割 |
|---|---|---|
| NetBox | v4.7.6 (netbox-docker 5.1.2) | デバイス・IP・ASN・BGP ピアの管理 |
| netbox-bgp | 0.20.2 | BGP Session / Peer Group などのモデルを追加 |
| Containerlab | 0.83+ | VyOS 3 台とリンクの起動 |
| VyOS | 1.5 (Stream) | eBGP ルータ 3 台。ISO からコンテナイメージを作成 |
| Ansible | ansible-core + netbox.netbox / vyos.vyos | NetBox → VyOS の設定反映 |

NetBox の初回起動時マイグレーションを含め、ホストに **8GB 程度のメモリ** を推奨します。

## 前提条件

- Linux (Containerlab は root 権限とネットワーク名前空間が必要です)
- Docker / Docker Compose v2
- [Containerlab](https://containerlab.dev/install/) 0.83 以上
- [uv](https://docs.astral.sh/uv/) (Makefile が Python 環境の作成に使用)
- sudo が使えること
- VyOS 1.5 Stream の ISO

### VyOS ISO の入手

[VyOS Stream のダウンロードページ](https://vyos.net/get/stream/) から
`vyos-1.5-stream-*-generic-amd64.iso` を取得してください。
LTS 版 (要サブスクリプション) でもかまいません。

VyOS は公式のコンテナイメージを配布していないため、ISO から
squashfs を取り出してコンテナ化します。手順は
[Containerlab の VyOS ドキュメント](https://containerlab.dev/manual/kinds/vyosnetworks_vyos/)
と同じです。

## クイックスタート

```bash
# 1. 設定ファイル (.env) を生成 (ランダムなパスワード類)
make init

# 2. VyOS の ISO からコンテナイメージ vyos:1.5 を作成
make vyos-image ISO=~/Downloads/vyos-1.5-stream-2025-Q1-generic-amd64.iso

# 3. NetBox + netbox-bgp をビルドして起動 (初回はマイグレーションで数分)
make netbox

# 4. ラボのデバイス / IP / ASN / BGP ピアを NetBox に投入
make seed

# 5. VyOS 3 台を起動
make deploy

# 6. NetBox の内容を VyOS に反映
make sync

# 7. BGP セッションと経路を確認
make verify
```

2 回目以降は `make netbox && make deploy && make sync` で OK です
(データは Docker ボリュームに保持されます)。

### アクセス先

| 何を | どこ |
|---|---|
| NetBox UI | <http://localhost:8000/> |
| ログイン | `admin` / `admin123` (`.env` の `NETBOX_ADMIN_PASSWORD`) |
| BGP ピア一覧 | Plugins → BGP → Sessions |
| VyOS r1 CLI | `sudo docker exec -it clab-netbox-bgp-r1 su - admin` |
| VyOS r1 SSH | `ssh admin@172.20.20.11` (パスワード `admin`) |
| NetBox API | <http://localhost:8000/api/plugins/bgp/session/> |

`make seed` の後、NetBox には次のデータが入ります。

- Site `BGP Lab`
- Manufacturer `VyOS` / Device type `VyOS 1.5` / Role `router`
- Device `r1` (AS65001, router-id 10.255.0.1)、`r2` (AS65002)、`r3` (AS65003)
- 各デバイスの local context data (API の `config_context`):
  ```json
  {"bgp": {"asn": 65001, "router_id": "10.255.0.1"}}
  ```
- 管理 IP `172.20.20.11-13/24`、リンク IP `10.0.12.0/30` など
- ASN 65001 / 65002 / 65003
- Peer Group `PG-EBGP-LAB`
- BGP Session 6 件 (両方向ずつ、status=active)

## 仕組み

### 1. NetBox が Source of Truth

BGP ピアは netbox-bgp の **BGP Session** として登録します。
1 つの Session は「片方向のピア」を表すので、実際の eBGP 1 本につき
**両端の 2 Session** を作ります (`r1→r2` と `r2→r1`)。

| Session のフィールド | ラボでの値 | 用途 |
|---|---|---|
| Device | r1 | ローカル側デバイス |
| Local address | 10.0.12.1/30 | ローカル側 IP |
| Local AS | AS65001 | デバイスの ASN と一致するか検証 |
| Remote address | 10.0.12.2/30 | `neighbor` の IP |
| Remote AS | AS65002 | `neighbor ... remote-as` |
| Status | active | `active` 以外は設定から除外 |
| Max prefixes | 100 | `maximum-prefix` |
| Description | r1 <-> r2 eBGP | `neighbor ... description` |

デバイス自身の ASN と router-id は、NetBox の Device の
**local context data** に置いています。API では `config_context` に
マージされて返るため、Ansible は `config_context.bgp.asn` /
`config_context.bgp.router_id` として読みます。

### 2. Ansible が NetBox から動的インベントリを作る

`ansible/playbooks/_discover.yml` が次を実行します。

1. `GET /api/dcim/devices/?role=router` でルータ一覧を取得
2. `GET /api/plugins/bgp/session/?status=active` で有効なピアを取得
3. `add_host` で Ansible のホストとして登録
   (`ansible_host` = 管理 IP、`bgp_sessions` = そのデバイスのピア)

インベントリファイルにルータを手書きする必要はありません。

### 3. 差分計算と投入

`ansible/templates/vyos_bgp.j2` が「望ましい設定」を生成し、
`ansible/playbooks/_apply_bgp.yml` が実行コンフィグとの差分だけを投入します。

1. VyOS で `show configuration commands` を実行
2. テンプレートから望ましい `set` 行を生成
3. フィルタ `vyos_bgp_delta` が両者を比較
4. 差分があるときだけ `vyos.vyos.vyos_config` で投入

生成される望ましい設定の例 (r1):

```
set interfaces loopback lo address 10.255.0.1/32
set protocols bgp system-as 65001
set protocols bgp parameters router-id 10.255.0.1
set protocols bgp parameters log-neighbor-changes
set protocols bgp neighbor 10.0.12.2 remote-as 65002
set protocols bgp neighbor 10.0.12.2 description 'r1 <-> r2 eBGP'
set protocols bgp neighbor 10.0.12.2 address-family ipv4-unicast
set protocols bgp neighbor 10.0.12.2 address-family ipv4-unicast soft-reconfiguration inbound
set protocols bgp neighbor 10.0.12.2 address-family ipv4-unicast maximum-prefix 100
set protocols bgp neighbor 10.0.13.2 remote-as 65003
...
set protocols bgp address-family ipv4-unicast network 10.255.0.1/32
```

差分のルール:

| 変更 | 生成されるコマンド |
|---|---|
| ピア追加 | その neighbor の `set` 行だけ |
| ピア削除 | `delete protocols bgp neighbor <ip>` |
| description 変更 | `set ... description '...'` のみ (セッションは切れない) |
| max-prefix 変更/削除 | 該当行の `set` / `delete` のみ |
| 差分なし | 何も送らない (no-op) |

`delete protocols bgp` のような全削除は行いません。管理対象外の BGP 設定
(このラボが解釈しない行) は消さずに残し、`unmanaged` として表示します。
差分計算の実装は [ansible/filter_plugins/vyos_bgp_delta.py](ansible/filter_plugins/vyos_bgp_delta.py)、
テストは [tests/test_vyos_bgp_delta.py](tests/test_vyos_bgp_delta.py) です。

## よく使うコマンド

```bash
make help          # ターゲット一覧
make render        # VyOS には触らず、望ましい設定だけ確認 (ansible/build/*.set)
make plan          # VyOS に問い合わせ、適用する差分だけを表示 (変更なし)
make sync          # NetBox → VyOS へ差分適用 (差分は debug で表示)
make test          # 差分計算ロジックのユニットテスト
make verify        # セッション Established とループバック間 ping を確認
make status        # コンテナ状態
make logs          # NetBox のログ
make down          # ラボ停止 (NetBox データは保持)
make clean         # ラボ + NetBox データを完全削除
```

`make render` の出力例:

```bash
cat ansible/build/r1.set
```

## 練習シナリオ

詳細は [docs/exercises.md](docs/exercises.md) を参照してください。

1. **ピアの説明を変える** — Description を編集 → `make sync` → description 行だけが更新され、セッションは切れない
2. **ピアを止める** — Status を `Planned` に変更 → `make sync` → 該当 neighbor だけ削除
3. **max-prefix を変える** — 100 → 10 に変更 → 該当行だけ更新
4. **API を叩く** — curl で Session 一覧を取得し、Ansible と同じデータを見る
5. **4 台目を追加する** — topology と seed を拡張して r4 を追加 (発展)
6. **ドリフトを直す** — VyOS に手で足した嘘のピアが `make sync` で消えることを確認
7. **管理外設定の扱い** — ラボが解釈しない BGP 設定が残ることを確認 (発展)

## トラブルシューティング

**NetBox が unhealthy のまま**
初回はマイグレーションに時間がかかります。`docker compose logs -f netbox` で
`Applying ...` が進んでいるか確認してください。完了後は自動で healthy になります。

**プラグインが読み込まれていない**
```bash
docker compose exec netbox /opt/netbox/venv/bin/python /opt/netbox/netbox/manage.py shell -c \
  "from django.conf import settings; print(settings.PLUGINS)"
# ['netbox_bgp'] と表示されれば OK
```

**API が 401 になる**
`make token` を実行してください。`.env` のトークンが有効ならそのまま使われ、
無効なら作り直されます。強制的にローテーションするには `FORCE=1 make token`。
NetBox 4.7 は v2 トークン (`nbt_<key>.<secret>`) を使い、Ansible は
`Authorization: Bearer ...` で送ります。

**`make deploy` が permission denied**
Containerlab は root が必要です。Makefile は非 root の場合 `sudo containerlab`
を使います。`sudo` なしで実行したい場合は rootless Docker と
Containerlab の rootless 対応を確認してください。

**VyOS に SSH できない**
```bash
sudo docker exec -it clab-netbox-bgp-r1 su - admin
show service ssh
```
Containerlab の VyOS は `admin:admin` で起動し、SSH 鍵も自動投入されます。
管理 IP は `172.20.20.11-13` です。

**ポート 8000 が使用中**
`compose.yml` の `ports:` を `"8001:8080"` などに変更し、`.env` の
`NETBOX_URL` も合わせて変更してください。

## ファイル構成

```
.
├── Makefile                  # すべての操作の入口
├── compose.yml               # NetBox / PostgreSQL / Redis
├── netbox/
│   ├── Dockerfile            # netbox-bgp をインストールした NetBox イメージ
│   ├── plugin_requirements.txt
│   └── configuration/plugins.py
├── clab/
│   ├── lab.clab.yml          # VyOS 3 台のトポロジ
│   └── vyos/
│       ├── Dockerfile        # ISO の rootfs から VyOS コンテナを作る
│       └── build-image.sh
├── ansible/
│   ├── requirements.yml      # netbox.netbox / vyos.vyos
│   ├── inventory/hosts.yml   # localhost のみ (ルータは NetBox から動的検出)
│   ├── playbooks/
│   │   ├── _discover.yml     # NetBox → Ansible インベントリ
│   │   ├── _render_bgp.yml   # 望ましい設定の生成のみ
│   │   ├── _plan_bgp.yml     # 差分のプレビュー
│   │   ├── _apply_bgp.yml    # 差分適用
│   │   ├── tasks/prepare_bgp.yml # 共通処理 (取得・生成・差分計算)
│   │   ├── sync_bgp.yml
│   │   ├── plan_bgp.yml
│   │   ├── render_bgp.yml
│   │   └── verify_bgp.yml
│   ├── filter_plugins/
│   │   └── vyos_bgp_delta.py # 実行コンフィグとの差分計算
│   └── templates/vyos_bgp.j2
├── scripts/
│   ├── init-env.sh
│   ├── netbox-token.sh
│   ├── wait-netbox.sh
│   └── seed_netbox.py        # ラボデータ投入 (冪等)
├── tests/
│   └── test_vyos_bgp_delta.py # 差分ロジックのユニットテスト
└── docs/
    ├── architecture.md
    └── exercises.md
```

## 制限・注意

- このラボは BGP ピア管理の練習用です。BFD、route-map、prefix-list の
  自動生成、NetBox への逆同期 (VyOS → NetBox) は実装していません。
- 差分適用の対象は、このラボが解釈するフィールド (system-as、router-id、
  neighbor、address-family、network、loopback) だけです。NetBox が管理しない
  BGP 設定を手で足した場合は削除せず、`unmanaged` として表示します。
- description や max-prefix の変更は該当行の set だけで済みますが、
  neighbor の追加・削除や remote-as の変更では該当セッションが切れます。
- netbox-bgp の Peer Group は「デフォルトを継承しない」仕様です。
  このラボではドキュメント目的で Session に紐付けているだけで、
  Ansible は Peer Group の値を展開しません。
- Containerlab の VyOS は Linux ホスト + root が前提です。Docker Desktop
  (macOS/Windows) や、ネットワーク名前空間を作れないコンテナ内では動作しません。
- `.env` には認証情報が入ります。コミットしないでください (`.gitignore` 済み)。

## 参考

- [netbox-bgp (NetBox Community)](https://github.com/netbox-community/netbox-bgp)
- [netbox-bgp ドキュメント](https://github.com/netbox-community/netbox-bgp/tree/main/docs)
- [netbox-docker](https://github.com/netbox-community/netbox-docker)
- [Containerlab: VyOS kind](https://containerlab.dev/manual/kinds/vyosnetworks_vyos/)
- [VyOS: Docker コンテナの作成](https://docs.vyos.io/en/latest/installation/virtual/docker.html)
- [vyos.vyos Ansible Collection](https://galaxy.ansible.com/ui/repo/published/vyos/vyos/)
