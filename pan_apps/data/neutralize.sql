-- A copy of a production database must not report to production's monitor:
-- its push would hide an outage there, or raise an alarm for the copy.
-- Both parameters the version check reads (models/monitor.py). A copy with
-- a monitor of its own gets its URL set again after the copy.
DELETE FROM ir_config_parameter
 WHERE key IN ('pan_apps.monitor_push_url', 'pan_self_learning.monitor_push_url');
