"""Enable the netbox-bgp plugin.

Copied to /etc/netbox/config/plugins.py inside the image.  NetBox executes
configuration fragments from that directory in lexical order, so this late
file overrides the empty PLUGINS list with our plugin enabled.
"""

PLUGINS = ["netbox_bgp"]

# No plugin-specific settings are required for this lab.  If you want to tweak
# netbox-bgp behaviour later, add them here, e.g.:
#
# PLUGINS_CONFIG = {
#     "netbox_bgp": {
#         "remote_address_strict": False,
#     },
# }
