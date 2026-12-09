{
    "name": "Pantalytics Apps",
    "summary": "Install and update Pantalytics apps from Odoo's own Apps",
    "version": "19.0.1.0.0",
    "category": "Hidden",
    "author": "Pantalytics",
    "website": "https://pantalytics.com",
    "license": "AGPL-3",
    "depends": ["base", "web", "base_setup"],
    "external_dependencies": {"python": ["cryptography", "requests"]},
    "data": [
        "security/ir.model.access.csv",
        "data/data.xml",
        "views/ir_module_module_views.xml",
        "views/res_config_settings_views.xml",
    ],
    "installable": True,
    "application": False,
}
