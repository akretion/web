{
    "name": "Resource Timeline",
    "summary": "Work orders and project tasks on one timeline, with load",
    "version": "20.0.1.0.0",
    "category": "Manufacturing",
    "license": "AGPL-3",
    "author": "Akretion",
    "depends": ["mrp", "project", "web_timeline"],
    "data": [
        "security/ir.access.csv",
        "views/timeline.xml",
    ],
    "assets": {
        "web.assets_backend": [
            "resource_timeline/static/src/*",
        ],
    },
    "installable": True,
}
