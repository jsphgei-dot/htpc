# Linux Mint 22 for the same end to end run as Containerfile, with LightDM's config dir in place of Plasma's login screen
# python3-venv and libxcb-cursor0 are left out on purpose, since install.sh should get them itself. cifs-utils comes with
# the Shared ROM folder part when it is turned on
FROM docker.io/linuxmintd/mint22.2-amd64
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
        systemd systemd-sysv udev dbus dbus-user-session polkitd pkexec sudo git procps diffutils findutils ca-certificates \
        python3 python3-evdev python3-dbus python3-gi python3-xlib python3-pip \
        xvfb xdotool curl unzip libgl1 libegl1 libxkbcommon0 libfontconfig1 libdbus-1-3 \
    && rm -rf /var/lib/apt/lists/*
RUN useradd -m -s /bin/bash tester \
    && echo 'tester ALL=(ALL) NOPASSWD: ALL' > /etc/sudoers.d/tester \
    && mkdir -p /var/lib/systemd/linger && touch /var/lib/systemd/linger/tester \
    && mkdir -p /etc/lightdm/lightdm.conf.d \
    && printf '# distro default\n[Seat:*]\ngreeter-session=slick-greeter\n' > /etc/lightdm/lightdm.conf.d/70-linuxmint.conf \
    && echo '//oldserver/ROMs /home/tester/Emulation/roms-share cifs credentials=/etc/old-cred,noauto,nofail,x-systemd.automount 0 0' >> /etc/fstab
RUN mkdir -p /home/tester/homebrew/plugins && chown tester:tester /home/tester/homebrew
RUN mkdir -p /etc/systemd/system/user@.service.d \
    && printf '[Service]\nEnvironment=XDG_RUNTIME_DIR=/run/user/%%i\n' > /etc/systemd/system/user@.service.d/e2e.conf
COPY flatpak-stub /usr/bin/flatpak
COPY distrobox-stub /usr/local/bin/distrobox
COPY pkexec-stub /usr/local/bin/pkexec
COPY steam-stub /usr/local/bin/steam
CMD ["/sbin/init"]
