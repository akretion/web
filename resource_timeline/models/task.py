from odoo import fields, models


class ProjectTask(models.Model):
    _inherit = "project.task"

    # Same definition as project_enterprise: both modules can coexist
    planned_date_begin = fields.Datetime("Start date", tracking=True, copy=False)
