# Build a containerized VyOS from the official ISO.
#
# VyOS does not publish a native container image: you take the ISO, extract
# its squashfs root filesystem and turn it into a container.  This matches the
# recipe documented by containerlab:
# https://containerlab.dev/manual/kinds/vyosnetworks_vyos/
#
# The result is a systemd-based image.  containerlab runs it privileged, which
# is why the `vyosnetworks_vyos` kind only works on a normal Linux host with
# root (not inside an unprivileged container).
FROM scratch

ADD rootfs.tar /

RUN for service in \
        getty.target \
        auditd.service \
        ; do systemctl mask "$service"; done \
    && systemctl disable kea-dhcp-ddns-server.service || true

HEALTHCHECK --start-period=10s CMD systemctl is-system-running

CMD ["/sbin/init"]
