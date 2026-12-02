ARG NETBOX_VERSION=v4.7.6-5.1.2
FROM netboxcommunity/netbox:${NETBOX_VERSION}

# netbox-bgp is installed into NetBox's virtualenv.  The official image uses
# uv, so we do the same instead of relying on pip being present.
COPY plugin_requirements.txt /opt/netbox/plugin_requirements.txt
RUN uv pip install --python /opt/netbox/venv/bin/python -r /opt/netbox/plugin_requirements.txt

# NetBox loads every .py file found in /etc/netbox/config in lexical order.
# Overwriting the upstream plugins.py fragment is the supported way to enable
# plugins in netbox-docker.
COPY --chmod=644 configuration/plugins.py /etc/netbox/config/plugins.py
