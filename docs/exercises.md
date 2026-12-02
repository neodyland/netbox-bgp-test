# 練習シナリオ

`make seed` → `make deploy` → `make sync` → `make verify` が通った状態を
前提にしています。各シナリオの後は、必要に応じて元に戻してください。

---

## 1. NetBox の中身を見る

1. <http://localhost:8000/> に `admin` / `admin123` でログイン
2. **Devices → r1** を開き、`Config Context` に以下があることを確認

   ```json
   {"bgp": {"asn": 65001, "router_id": "10.255.0.1"}}
   ```

3. **Plugins → BGP → Sessions** を開く
   - 6 件の Session がある
   - それぞれ `r1 -> r2` のように両方向が登録されている
   - Status はすべて Active

4. r1 の Session を 1 つ開き、Local Address / Remote Address / Remote AS が
   リンクの IP と ASN になっていることを確認

**確認ポイント**: BGP は両端に設定が必要なので、Session も両方向に
存在する必要があります。

---

## 2. ピアの説明を変えて反映する

1. Plugins → BGP → Sessions → `r1-r2` を編集
2. Description を `r1 <-> r2 eBGP` から `r1 <-> r2 (practice)` に変更
3. 保存
4. ターミナルで生成内容を確認 (VyOS には触らない)

   ```bash
   make render
   grep description ansible/build/r1.set
   ```

   期待する出力:

   ```
   set protocols bgp neighbor 10.0.12.2 description 'r1 <-> r2 (practice)'
   ```

5. 反映

   ```bash
   make sync
   ```

6. VyOS で確認

   ```bash
   sudo docker exec -it clab-netbox-bgp-r1 su - admin
   show ip bgp neighbors 10.0.12.2 | include Description
   ```

`make sync` は BGP ツリーを作り直すため、この時点でセッションが
一瞬ダウンします。`make verify` で再確立を確認できます。

---

## 3. ピアを止める (Status を変更)

NetBox の Status は Ansible のフィルタ条件です (`status=active` のみ取得)。

1. Sessions → `r1-r2` と `r2-r1` の **両方** を編集し、Status を `Planned` に
2. `make sync`
3. r1 で確認

   ```bash
   show ip bgp summary
   ```

   `10.0.12.2` の neighbor が消えているはずです。

4. ループバック ping も失敗することを確認

   ```bash
   ping 10.255.0.2 count 3
   ```

   → r2 への経路がなくなるため `100% packet loss`。

5. 元に戻す: 2 件とも Status を `Active` に戻し、`make sync` → `make verify`

**重要**: 片側だけ Planned にすると、もう片側は neighbor を張り続けます
(Established にはならない)。両方向を揃えるのが運用のコツです。

---

## 4. max-prefix を変える

1. Sessions → `r1-r2` を編集し、Max Prefixes を `100` → `10` に変更
2. `make sync`
3. r1 で確認

   ```bash
   show ip bgp neighbors 10.0.12.2
   ```

   `maximum-prefix 10` (または Maximum prefixes 10) が表示されます。

4. 元に戻す: `100` に戻して `make sync`

---

## 5. NetBox API を直接叩く

`.env` のトークンは NetBox 4.7 の v2 トークン (`nbt_...`) です。
Ansible と同じデータを curl で確認します。

```bash
set -a; . ./.env; set +a

# 有効な BGP Session 一覧
curl -s -H "Authorization: Bearer $NETBOX_TOKEN" \
  "http://127.0.0.1:8000/api/plugins/bgp/session/?status=active&limit=2" \
  | python3 -m json.tool | head -60
```

`device`、`local_address`、`remote_address`、`remote_as` が
ネストしたオブジェクトで返ることが分かります。Ansible はこの JSON を
そのままテンプレートに渡しています。

デバイス一覧 (Ansible の動的インベントリと同じクエリ):

```bash
curl -s -H "Authorization: Bearer $NETBOX_TOKEN" \
  "http://127.0.0.1:8000/api/dcim/devices/?role=router" \
  | python3 -c 'import json,sys; d=json.load(sys.stdin); [print(x["name"], x["primary_ip4"]["address"], x["config_context"]) for x in d["results"]]'
```

---

## 6. 設定ドリフトを検出して直す

NetBox が正であることを確認する実験です。

1. r1 に手で「嘘のピア」を追加する

   ```bash
   sudo docker exec -it clab-netbox-bgp-r1 su - admin
   configure
   set protocols bgp neighbor 10.0.99.1 remote-as 64999
   commit
   save
   exit
   ```

2. r1 で確認

   ```bash
   show ip bgp summary
   ```

   `10.0.99.1` が表示される (Idle のまま)。

3. `make sync` を実行

4. もう一度 `show ip bgp summary`

   `10.0.99.1` が消え、NetBox にある 2 ピアだけに戻ります。

これは「`delete protocols bgp` で全部消して作り直す」実装の副作用でも
あります。差分適用にしたい場合はシナリオ 8 を参照してください。

---

## 7. 4 台目 (r4) を追加する 【発展】

r1/r2/r3 にフルメッシュで接続する r4 (AS65004) を追加します。
2 つのファイルを編集します。

### 7.1 Containerlab トポロジ

`clab/lab.clab.yml` の `nodes` に追加:

```yaml
    r4:
      kind: vyosnetworks_vyos
      image: vyos:1.5
      mgmt-ipv4: 172.20.20.14
```

`links` に 3 本追加:

```yaml
    - endpoints: ["r1:eth3", "r4:eth1"]
      ipv4: ["10.0.14.1/30", "10.0.14.2/30"]
    - endpoints: ["r2:eth3", "r4:eth2"]
      ipv4: ["10.0.24.1/30", "10.0.24.2/30"]
    - endpoints: ["r3:eth3", "r4:eth3"]
      ipv4: ["10.0.34.1/30", "10.0.34.2/30"]
```

### 7.2 シードデータ

`scripts/seed_netbox.py` の `ROUTERS` に追加します。
既存の r1/r2/r3 にも eth3 のアドレスを足してください。

```python
# r1 の interfaces に追加
"eth3": "10.0.14.1/30",
# r2 の interfaces に追加
"eth3": "10.0.24.1/30",
# r3 の interfaces に追加
"eth3": "10.0.34.1/30",
```

r4 本体:

```python
    {
        "name": "r4",
        "asn": 65004,
        "router_id": "10.255.0.4",
        "mgmt": "172.20.20.14/24",
        "interfaces": {
            "eth1": "10.0.14.2/30",
            "eth2": "10.0.24.2/30",
            "eth3": "10.0.34.2/30",
        },
    },
```

`SESSIONS` に 6 件追加 (r1↔r4、r2↔r4、r3↔r4 の両方向):

```python
    ("r1", "r4", "10.0.14.1/30", "10.0.14.2/30"),
    ("r4", "r1", "10.0.14.2/30", "10.0.14.1/30"),
    ("r2", "r4", "10.0.24.1/30", "10.0.24.2/30"),
    ("r4", "r2", "10.0.24.2/30", "10.0.24.1/30"),
    ("r3", "r4", "10.0.34.1/30", "10.0.34.2/30"),
    ("r4", "r3", "10.0.34.2/30", "10.0.34.1/30"),
```

### 7.3 反映

```bash
sudo containerlab deploy -t clab/lab.clab.yml --reconfigure
make seed
make sync
make verify
```

`--reconfigure` で既存の r1/r2/r3 に eth3 が追加され、r4 が起動します。
その後 `make seed` で r4 と新しい Session が NetBox に入り、
`make sync` で 4 台すべてに設定が入ります。

`make verify` は全ルータのループバック間 ping を行うため、
フルメッシュでないと失敗します。r4 を 1 リンクだけつなぐ場合は、
`verify_bgp.yml` の ping 部分を調整してください。

---

## 8. 差分適用に改造する 【発展】

現在の実装は毎回 `delete protocols bgp` するため、変更時にセッションが
切れます。実運用に近づけるには、次のような流れに変えます。

1. `vyos.vyos.vyos_command` で現在の設定を取得

   ```
   show configuration commands | match '^set protocols bgp'
   ```

2. テンプレートが生成した `set` 行との差分を計算
   - 追加行: 生成側にだけある行
   - 削除行: 現状側にだけある行
3. 追加だけなら `vyos_config lines: [...]` で適用
4. 削除は子ノードから順に `delete` する
   (例: `delete protocols bgp neighbor 10.0.12.2` で neighbor 配下ごと消える)
5. 差分がなければタスクをスキップ (`when: diff.added or diff.removed`)

注意点:

- VyOS の `show configuration commands` は引用符や並び順が生成側と
  一致しないことがあります。比較前に正規化が必要です。
- `delete protocols bgp neighbor X` は X 配下の設定をまとめて消せるので、
  リーフごとに delete するより安全です。
- 削除と追加を 1 コミットにまとめると、意図しない瞬間的な設定を避けられます。

---

## 9. ポリシーを足す 【発展】

netbox-bgp には Prefix List / Routing Policy / Community List の
モデルもあります。練習として次を追加できます。

1. NetBox で Prefix List を作成 (例: `PL-LOOPBACKS`、10.255.0.0/24 le 32)
2. Routing Policy を作成し、Session の Import/Export Policy に設定
3. `vyos_bgp.j2` に `set policy prefix-list ...` と
   `set protocols bgp neighbor ... address-family ipv4-unicast route-map ...`
   を追加
4. `make render` で生成内容を確認してから `make sync`

netbox-bgp はポリシーを自動展開しないため、「NetBox のどのフィールドを
VyOS のどの設定にマップするか」を自分で決める必要があります。
これが Source of Truth 運用の設計ポイントです。
