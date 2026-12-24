import os

# Documentation addresses, so tests never depend on a local config.env.
os.environ['MONITOR_ISP_DNS'] = '192.0.2.1,192.0.2.2'
os.environ['MONITOR_ISP_DNS6'] = '2001:db8::1,2001:db8::2'
