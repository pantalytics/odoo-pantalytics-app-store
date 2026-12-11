{
    "name": "Pantalytics Apps",
    "summary": "Install and update Pantalytics apps from Odoo's own Apps, and propose and vote on ideas for them",
    "version": "19.0.1.4.1",
    "category": "Hidden",
    "author": "Pantalytics",
    "website": "https://pantalytics.com",
    "license": "AGPL-3",
    "depends": ["base", "web", "base_setup", "base_import_module"],
    "external_dependencies": {"python": ["cryptography", "requests"]},
    "data": [
        "security/ir.model.access.csv",
        "data/data.xml",
        "views/ir_module_module_views.xml",
        "views/res_config_settings_views.xml",
        "views/apps_menu.xml",
        "views/idea_views.xml",
    ],
    "assets": {
        "web.assets_backend": ["pan_apps/static/src/apps_page.scss"],
    },
    "installable": True,
    "application": False,
}
