# アーキテクチャ

## 目的

NetBox を BGP ピアの Source of Truth として運用するときの、
「データモデル → 設定生成 → デバイス反映 → 検証」の流れを
小さなラボで再現します。

- ピアの追加・変更・削除は **NetBox の UI / API** で行う
- ルータには直接ログインして BGP を設定しない
- Ansible を実行すると、NetBox の内容にルータが収束する

## ネットワーク

```
        r1 (AS65001)                  r2 (AS65002)
        lo: 10.255.0.1/32             lo: 10.255.0.2/32
        mgmt: 172.20.20.11            mgmt: 172.20.20.12
             │  eth1        eth1 │
             │  10.0.12.1/30      │
             │  10.0.12.2/30      │
             │                    │
       eth2  │                    │  eth2
  10.0.13.1/30                10.0.23.1/30
             │                    │
             └──────── r3 ────────┘
                  (AS65003)
                  lo: 10.255.0.3/32
                  mgmt: 172.20.20.13
                  eth1: 10.0.13.2/30
                  eth2: 10.0.23.2/30
```

- データリンクはすべて `/30` の直接接続。eBGP はデフォルト TTL 1 で成立する。
- ループバック `/32` を BGP の `network` ステートメントで広告し、
  `verify` でルータ間のループバック ping を確認する。
- 管理ネットワークは Containerlab のデフォルト (172.20.20.0/24)。
  Ansible はホストからこのアドレスに SSH する。

## データモデル

### コア NetBox

| オブジェクト | 例 | 備考 |
|---|---|---|
| Site | BGP Lab | |
| Manufacturer / Device type | VyOS / VyOS 1.5 | |
| Device role | router | Ansible の検索条件 (`role=router`) |
| Device | r1, r2, r3 | `config_context.bgp` に ASN と router-id |
| Interface | eth0, eth1, eth2, lo | eth0 は mgmt_only |
| IP Address | 172.20.20.11/24, 10.0.12.1/30, 10.255.0.1/32 | Device の primary_ip4 は管理 IP |
| ASN | 65001, 65002, 65003 | netbox-bgp の Session から参照 |

Device の `config_context`:

```json
{
  "bgp": {
    "asn": 65001,
    "router_id": "10.255.0.1"
  }
}
```

NetBox には「デバイスの ASN」というコアフィールドがないため、
BGP の文脈で使う値は Device の local context data に置いています
(API では `config_context` にマージされて返ります)。実運用では
custom field や Config Context オブジェクトに置き換えても同じです。

### netbox-bgp

| モデル | このラボでの使い方 |
|---|---|
| BGP Session | 1 本のピアの片側。6 件 (3 リンク × 両方向) |
| Peer Group | `PG-EBGP-LAB`。ドキュメント用に Session から参照 |
| ASN | コアの `ipam.ASN` を参照 |

Session の主なフィールド:

| フィールド | 例 | 設定への変換 |
|---|---|---|
| `device` | r1 | どのルータに投入するか |
| `local_address` | 10.0.12.1/30 | 検証用 (ローカル IP) |
| `local_as` | AS65001 | デバイス ASN と一致するか検証 |
| `remote_address` | 10.0.12.2/30 | `neighbor <ip>` |
| `remote_as` | AS65002 | `neighbor <ip> remote-as` |
| `description` | r1 <-> r2 eBGP | `neighbor <ip> description` |
| `max_prefixes` | 100 | `... maximum-prefix` |
| `status` | active | `active` 以外は生成対象外 |

**重要**: netbox-bgp の Session は片方向です。BGP は両端に設定が必要なので、
1 本のリンクにつき 2 件の Session を作ります。片方だけ作ると、
そのルータからはピアを張ろうとしますが、相手側に設定がなく Established に
なりません。`make seed` は最初から両方向を作ります。

## 処理の流れ

```
make sync
  │
  ├─ Play 1: _discover.yml (localhost)
  │   ├─ GET /api/dcim/devices/?role=router&status=active
  │   ├─ GET /api/plugins/bgp/session/?status=active
  │   └─ add_host: r1/r2/r3
  │       ansible_host, netbox_device_id, bgp_asn, bgp_router_id, bgp_sessions
  │
  ├─ Play 2: _apply_bgp.yml (r1/r2/r3, network_cli)
  │   ├─ assert: config_context が存在する
  │   ├─ assert: 各 Session の local_as == デバイス ASN
  │   ├─ vyos_command: show configuration commands
  │   ├─ template: vyos_bgp.j2 → ansible/build/<host>.set
  │   ├─ filter: vyos_bgp_delta(running, desired) → commands
  │   ├─ changed なら vyos_config: lines=commands, match=none, save=true
  │   └─ changed でなければ何も送らない
  │
  └─ 完了
```

`_render_bgp.yml` は Play 2 の template までを実行し、VyOS には接続しません。
CI やレビューで「どの設定が生成されるか」を確認する用途です。
`_plan_bgp.yml` (`make plan`) は VyOS に接続して差分を計算しますが、
`vyos_config` は実行しません。適用前のレビューに使えます。

### 望ましい設定 (r1 の例)

```
set interfaces loopback lo address 10.255.0.1/32
set protocols bgp system-as 65001
set protocols bgp parameters router-id 10.255.0.1
set protocols bgp parameters log-neighbor-changes
set protocols bgp neighbor 10.0.12.2 remote-as 65002
...
set protocols bgp address-family ipv4-unicast network 10.255.0.1/32
```

これは「あるべき状態」であり、そのまま投入するものではありません。
`ansible/filter_plugins/vyos_bgp_delta.py` が実行コンフィグと比較し、
足りない行・変わった行・消すべき行だけを生成します。

### 差分適用の仕組み

`show configuration commands` の出力と、テンプレートが生成した `set` 行を
同じモデルにパースして比較します。

| 状況 | 生成されるコマンド |
|---|---|
| ピア追加 | 新しい neighbor の `set` 行一式 |
| ピア削除 | `delete protocols bgp neighbor <ip>` (配下ごと) |
| description 変更 | `set ... description '...'` のみ |
| description 削除 | `delete ... description` |
| max-prefix 変更 | `set ... maximum-prefix <n>` |
| max-prefix 削除 | `delete ... maximum-prefix` |
| address-family 削除 | `delete ... address-family ipv4-unicast` (子はまとめて消える) |
| network 追加/削除 | 該当行の `set` / `delete` |
| loopback 変更 | 旧アドレスの `delete` + 新アドレスの `set` |
| 差分なし | コマンドなし (デバイスへ何も送らない) |

削除は「消える親ノード」単位でまとめます。たとえば neighbor 自体が
消える場合は、その下の description や maximum-prefix を個別に消さず、
`delete protocols bgp neighbor <ip>` 1 行にします。反対に description だけ
変わった場合は neighbor を消さないため、セッションは切断されません。

このラボが解釈しない BGP 設定 (例: `set protocols bgp parameters bestpath ...`)
は削除せず、`unmanaged` として debug に表示します。管理対象を広げたいときは
パーサと差分ロジックにフィールドを追加します。

`make test` で差分ロジックのユニットテスト (neighbor 追加/削除、description
変更、max-prefix 変更、AF 削除など) を実行できます。

### なぜ Ansible のインベントリを手書きしないのか

ルータの一覧も NetBox が持っているため、`add_host` で動的に組み立てます。
新しいルータを NetBox に追加すれば、Ansible 側のホスト定義を編集せずに
対象になります (ただし現状の `verify` は全ルータ間 ping を前提にしている
ため、トポロジに合わせた調整は必要です)。

## 拡張ポイント

| やりたいこと | 変更する場所 |
|---|---|
| ピアの追加 | NetBox UI / API (両方向) |
| ルータの追加 | `clab/lab.clab.yml` + `scripts/seed_netbox.py` |
| 設定の項目を増やす | `ansible/templates/vyos_bgp.j2`、`vyos_bgp_delta.py`、Session のフィールド |
| 差分ルールを増やす | `ansible/filter_plugins/vyos_bgp_delta.py` のパーサ / 比較処理 |
| BFD を有効化 | `extra_attributes` に `bfd: true` を入れ、テンプレートで展開 |
| ポリシー (prefix-list / route-map) | netbox-bgp の Prefix List / Routing Policy モデルを追加し、テンプレートで参照 |

## 参考実装との違い

- netbox-bgp は設定生成を行いません。Ansible 側で「どう解釈するか」を
  決める必要があります。このラボでは最小限の解釈だけを実装しています。
- Peer Group は設定の継承をしません (プラグインの仕様)。実運用で
  グループ値を展開したい場合は、Ansible 側で明示的に読み取ってマージします。
- NetBox への逆同期 (コンフィグ取り込み) はありません。設定の正は常に
  NetBox です。
