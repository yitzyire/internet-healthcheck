# Migrate from internet-monitor

The project used to be called `internet-monitor`. The service, system user, folders and main file are now named `internet-healthcheck`. These steps move an existing install, keeping its settings and history.

They assume the original names and folders from the install instructions. Monitoring stops until the last step.

1. Stop the old service:

   ```bash
   sudo systemctl disable --now internet-monitor
   ```

2. Rename the user, group and folders:

   ```bash
   sudo usermod --login internet-healthcheck internet-monitor
   sudo groupmod --new-name internet-healthcheck internet-monitor
   sudo mv -T /opt/internet-monitor /opt/internet-healthcheck
   sudo mv -T /var/lib/internet-monitor /var/lib/internet-healthcheck
   ```

   If any of these fails, stop and fix it before continuing. Otherwise the new service may fail to start, or start with an empty history.

3. From a copy of this repository, install the new files:

   ```bash
   sudo cp -r *.py web /opt/internet-healthcheck/
   sudo cp deploy/internet-healthcheck.service /etc/systemd/system/
   ```

4. If `config.env` sets `MONITOR_DB` to the old folder, update it. This does nothing otherwise:

   ```bash
   sudo sed -i 's#^MONITOR_DB=/var/lib/internet-monitor/#MONITOR_DB=/var/lib/internet-healthcheck/#' /opt/internet-healthcheck/config.env
   ```

5. Start the new service:

   ```bash
   sudo systemctl daemon-reload
   sudo systemctl enable --now internet-healthcheck
   systemctl status internet-healthcheck
   ```

6. Open the dashboard and check that your history is there. Then remove the old files:

   ```bash
   sudo rm /etc/systemd/system/internet-monitor.service /opt/internet-healthcheck/internet_monitor.py
   sudo systemctl daemon-reload
   ```

The `MONITOR_*` setting names and the port have not changed, so other settings and port-based firewall rules still apply. If you customised the old service with `systemctl edit`, make the same changes to the new one before step 5.
