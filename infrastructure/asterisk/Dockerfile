FROM debian:12.13-slim AS build
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential ca-certificates curl patch pkg-config python3 bzip2 xz-utils \
    libedit-dev libjansson-dev libsqlite3-dev libssl-dev libxml2-dev uuid-dev zlib1g-dev
WORKDIR /build
RUN curl -fsSLO --retry 3 https://downloads.asterisk.org/pub/telephony/asterisk/releases/asterisk-22.12.0.tar.gz \
    && echo 'f8b2ba98aac6c4ff3376bc0a2868bea6ed577ca684efb7ec739ae6e8ce6e35e2  asterisk-22.12.0.tar.gz' | sha256sum -c - \
    && tar -xzf asterisk-22.12.0.tar.gz
WORKDIR /build/asterisk-22.12.0
RUN ./configure --with-pjproject-bundled --without-dahdi --without-pri \
    && make menuselect.makeopts \
    && menuselect/menuselect --disable-category MENUSELECT_CORE_SOUNDS \
       --disable-category MENUSELECT_MOH --disable-category MENUSELECT_EXTRA_SOUNDS menuselect.makeopts \
    && make -j2 && make DESTDIR=/stage install \
    && install -Dm644 COPYING /stage/usr/share/doc/asterisk/COPYING
RUN install -Dm644 third-party/pjproject/source/COPYING /stage/usr/share/doc/pjproject/COPYING

FROM debian:12.13-slim
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl gettext-base gosu \
    libedit2 libjansson4 libsqlite3-0 libssl3 libxml2 libuuid1 zlib1g \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --system --user-group --no-create-home asterisk \
    && mkdir -p /etc/asterisk /recordings /var/run/asterisk /var/log/asterisk /var/spool/asterisk /var/lib/asterisk
COPY --from=build /stage/usr/ /usr/
COPY --from=build /stage/var/lib/asterisk/ /var/lib/asterisk/
COPY config/ /templates/
COPY --chmod=0755 entrypoint.sh finalize-recording.sh link-demo.sh /usr/local/bin/
ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]
