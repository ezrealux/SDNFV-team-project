FROM ubuntu:24.04

ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends \
        ca-certificates curl gnupg \
        mininet iproute2 net-tools iputils-ping ethtool tcpdump \
        python3 python3-venv python3-pip \
    && rm -rf /var/lib/apt/lists/*

# p4c 與 BMv2 使用 p4lang 在 openSUSE Build Service 發布的預編譯套件
RUN curl -fsSL https://download.opensuse.org/repositories/home:/p4lang/xUbuntu_24.04/Release.key \
        | gpg --dearmor -o /etc/apt/trusted.gpg.d/p4lang.gpg \
    && echo "deb https://download.opensuse.org/repositories/home:/p4lang/xUbuntu_24.04/ /" \
        > /etc/apt/sources.list.d/p4lang.list \
    && apt-get update && apt-get install -y --no-install-recommends p4lang-p4c p4lang-bmv2 \
    && rm -rf /var/lib/apt/lists/*

# iperf3 is a separate step so the p4lang layer above can stay cached
RUN apt-get update && apt-get install -y --no-install-recommends iperf3 \
    && rm -rf /var/lib/apt/lists/*

# venv 開 system-site-packages，才能 import apt 裝的 mininet 與 bmv2 的 thrift runtime
COPY requirements.txt /tmp/requirements.txt
RUN python3 -m venv --system-site-packages /opt/venv \
    && /opt/venv/bin/pip install --no-cache-dir -r /tmp/requirements.txt

ENV PATH=/opt/venv/bin:$PATH \
    PYTHONPATH=/work/src \
    PYTHONDONTWRITEBYTECODE=1

COPY docker/entrypoint.sh /usr/local/bin/entrypoint.sh
RUN chmod +x /usr/local/bin/entrypoint.sh
WORKDIR /work
ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]
CMD ["bash"]
