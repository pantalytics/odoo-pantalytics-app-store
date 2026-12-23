Changelog
=========

19.0.1.21.0
-----------

- Updates install by themselves. The Automatic Updates switch in Settings is gone.
- On an Odoo you host yourself where Automatic Updates was off, it stays off: the
  app shows Update. Remove the system parameter ``pan_apps.auto_update`` to get
  updates by themselves.
- On an Odoo that Pantalytics hosts, the old setting has no effect.
- An app whose update failed shows why, and Update.
