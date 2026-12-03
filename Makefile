SHELL := /bin/bash

# Keep build/uv/ansible state inside the repo.  This is a no-op on a normal
# workstation and also keeps the lab self-contained in restricted sandboxes.
export BUILDX_CONFIG ?= $(CURDIR)/.cache/buildx
export UV_CACHE_DIR ?= $(CURDIR)/.cache/uv
export ANSIBLE_HOME ?= $(CURDIR)/.cache/ansible

DC := docker compose
PY := .venv/bin/python
ANSIBLE := .venv/bin/ansible-playbook

ifeq ($(shell id -u),0)
CLAB := containerlab
else
CLAB := sudo containerlab
endif

.PHONY: help init netbox token seed venv render plan sync verify test deploy vyos-image up down status logs clean

help: ## このヘルプを表示
	@echo "netbox-bgp 練習台"
	@echo
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) \
		| awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-12s\033[0m %s\n", $$1, $$2}'

.env:
	./scripts/init-env.sh

init: .env ## .env を生成（初回のみ）

netbox: .env ## NetBox + netbox-bgp をビルドして起動
	$(DC) up -d postgres redis
	$(DC) up -d --build netbox
	./scripts/wait-netbox.sh
	$(DC) up -d netbox-worker

token: netbox ## NetBox API トークンを作成して .env に保存
	./scripts/netbox-token.sh

seed: netbox venv ## ラボのデバイス/IP/ASN/BGPピアを NetBox に投入
	./scripts/netbox-token.sh
	$(PY) scripts/seed_netbox.py

venv: .venv/.ansible-ready ## Ansible 実行環境とコレクションを用意

.venv/.ansible-ready: scripts/requirements.txt ansible/requirements.yml ansible.cfg
	uv venv --allow-existing .venv
	uv pip install --python $(PY) -r scripts/requirements.txt "ansible-core>=2.17"
	.venv/bin/ansible-galaxy collection install -r ansible/requirements.yml -p ansible/collections
	touch $@

render: venv ## NetBox から設定を生成するだけ（VyOS には投入しない）
	set -a; . ./.env; set +a; $(ANSIBLE) ansible/playbooks/render_bgp.yml

plan: venv ## 差分を表示する（VyOS へは適用しない）
	set -a; . ./.env; set +a; $(ANSIBLE) ansible/playbooks/plan_bgp.yml

sync: venv ## NetBox のピア情報を VyOS に差分適用
	set -a; . ./.env; set +a; $(ANSIBLE) ansible/playbooks/sync_bgp.yml

verify: venv ## BGP セッションと経路を確認
	set -a; . ./.env; set +a; $(ANSIBLE) ansible/playbooks/verify_bgp.yml

test: venv ## 差分計算ロジックのユニットテスト
	$(PY) -m unittest discover -s tests -v

vyos-image: ## VyOS ISO からコンテナイメージを作成: make vyos-image ISO=/path/to/vyos.iso
	@test -n "$(ISO)" || { echo "usage: make vyos-image ISO=/path/to/vyos-1.5-stream.iso"; exit 1; }
	./clab/vyos/build-image.sh "$(ISO)"

deploy: .env ## Containerlab で 3 台の VyOS を起動
	$(CLAB) deploy -t clab/lab.clab.yml

up: netbox seed deploy sync ## NetBox 起動 → データ投入 → VyOS 起動 → BGP 反映

down: ## ラボを停止（NetBox のデータは保持）
	-$(CLAB) destroy -t clab/lab.clab.yml --cleanup
	$(DC) down

status: ## 起動状態を表示
	-$(CLAB) inspect -t clab/lab.clab.yml
	$(DC) ps

logs: ## NetBox のログを追う
	$(DC) logs -f --tail=100 netbox

clean: ## ラボと NetBox のデータを完全削除
	-$(CLAB) destroy -t clab/lab.clab.yml --cleanup
	$(DC) down -v
	rm -rf ansible/build
