from collections import defaultdict
from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.fields import Command as cmd
from odoo.tools import SQL, drop_view_if_exists

# Beyond this window, background (unavailability / load) is not computed
MAX_DAYS = 93
# Load ratio thresholds for the coloring of daily cells
WARN_RATIO = 0.8


def _aware(dt):
    """Naive UTC datetime (ORM value) -> aware UTC datetime."""
    return dt.replace(tzinfo=UTC)


def _hours(intervals):
    return sum((e - s).total_seconds() for s, e in intervals) / 3600


def _overlap(slots, start, stop):
    return [(max(s, start), min(e, stop)) for s, e in slots if s < stop and e > start]


def _by_day(intervals, tz):
    """Split intervals on local midnights: {date: hours}."""
    res = defaultdict(float)
    for start, stop in intervals:
        cur = start.astimezone(tz)
        stop = stop.astimezone(tz)
        while cur < stop:
            midnight = datetime.combine(cur.date() + timedelta(days=1), time.min, tz)
            end = min(stop, midnight)
            res[cur.date()] += (end - cur).total_seconds() / 3600
            cur = end
    return res


class ResourceTimeline(models.Model):
    """Union of work orders and project tasks, planned on resources.

    Work centers and employees are both resource.resource records, which
    gives a common axis for the timeline. Writes are forwarded to the
    original records, so their business logic applies.
    """

    _name = "resource.timeline"
    _description = "Resource timeline"
    _auto = False
    _order = "date_start"

    res_model = fields.Char(readonly=True)
    res_id = fields.Integer(readonly=True)
    kind = fields.Selection([("wo", "Work order"), ("task", "Task")], readonly=True)
    name = fields.Char(readonly=True)
    date_start = fields.Datetime("Start")
    date_stop = fields.Datetime("End")
    resource_id = fields.Many2one("resource.resource")
    hours = fields.Float("Planned hours")
    state = fields.Char(readonly=True)
    project_id = fields.Many2one("project.project", readonly=True)
    production_id = fields.Many2one("mrp.production", readonly=True)
    company_id = fields.Many2one("res.company", readonly=True)
    dep_ids = fields.Many2many(
        "resource.timeline",
        relation="resource_timeline_dep_rel",
        column1="src_id",
        column2="dep_id",
        compute="_compute_dep_ids",
        string="Blocked by",
    )

    def init(self):
        # id encodes the origin: x1 = work order, x2 = task
        drop_view_if_exists(self.env.cr, self._table)
        self.env.cr.execute(
            SQL("""
            CREATE VIEW resource_timeline AS (
                SELECT
                    wo.id * 10 + 1 AS id,
                    'mrp.workorder' AS res_model,
                    wo.id AS res_id,
                    'wo' AS kind,
                    mo.name || ' - ' || wo.name AS name,
                    wo.date_start,
                    wo.date_finished AS date_stop,
                    wc.resource_id,
                    wo.duration_expected / 60.0 AS hours,
                    wo.state::varchar AS state,
                    NULL::integer AS project_id,
                    wo.production_id,
                    mo.company_id
                FROM mrp_workorder wo
                JOIN mrp_production mo ON mo.id = wo.production_id
                JOIN mrp_workcenter wc ON wc.id = wo.workcenter_id
                WHERE wo.date_start IS NOT NULL
                    AND wo.state NOT IN ('done', 'cancel')
            UNION ALL
                SELECT
                    t.id * 10 + 2,
                    'project.task',
                    t.id,
                    'task',
                    t.name,
                    t.planned_date_begin,
                    t.date_deadline,
                    r.id,
                    t.allocated_hours,
                    t.state::varchar,
                    t.project_id,
                    NULL::integer,
                    t.company_id
                FROM project_task t
                -- first assignee having a resource (employee)
                LEFT JOIN LATERAL (
                    SELECT rr.id
                    FROM project_task_user_rel rel
                    JOIN resource_resource rr
                        ON rr.user_id = rel.user_id AND rr.active
                    WHERE rel.task_id = t.id
                    ORDER BY rel.user_id, rr.id
                    LIMIT 1
                ) r ON true
                WHERE t.active
                    AND t.planned_date_begin IS NOT NULL
                    AND t.date_deadline IS NOT NULL
                    AND t.state NOT IN ('1_done', '1_canceled')
            )
            """)
        )

    def _compute_dep_ids(self):
        for rec in self:
            if rec.kind == "wo":
                deps = self.env["mrp.workorder"].browse(rec.res_id)
                ids = [d.id * 10 + 1 for d in deps.blocked_by_workorder_ids]
            else:
                deps = self.env["project.task"].browse(rec.res_id)
                ids = [d.id * 10 + 2 for d in deps.depend_on_ids]
            rec.dep_ids = self.browse(ids).exists()

    # ------------------------------------------------------------------
    # Writes are forwarded to the original records
    # ------------------------------------------------------------------
    def write(self, vals):
        for rec in self:
            if rec.kind == "wo":
                rec._write_workorder(vals)
            else:
                rec._write_task(vals)
        # SQL view: drop the ORM cache to read fresh values
        self.env.invalidate_all()
        return True

    def _write_workorder(self, vals):
        wo = self.env["mrp.workorder"].browse(self.res_id)
        new = {}
        start = fields.Datetime.to_datetime(vals.get("date_start"))
        if "date_start" in vals and start != self.date_start:
            # moved: mrp recomputes the end from the expected duration
            new["date_start"] = vals["date_start"]
            new["date_finished"] = vals.get("date_stop") or wo.date_finished
        elif "date_stop" in vals:
            # only resized: mrp recomputes the expected duration
            new["date_finished"] = vals["date_stop"]
        if "resource_id" in vals and vals["resource_id"] != self.resource_id.id:
            wc = self.env["mrp.workcenter"].search(
                [("resource_id", "=", vals["resource_id"] or 0)], limit=1
            )
            if not wc:
                raise UserError(
                    self.env._("A work order can only be planned on a work center.")
                )
            new["workcenter_id"] = wc.id
        if new:
            wo.write(new)
        if "hours" in vals:
            # duration alone does not move the end (onchange in mrp): do it here
            wo.write({"duration_expected": vals["hours"] * 60})
            if wo.date_start:
                wo.with_context(bypass_duration_calculation=True).date_finished = (
                    wo._calculate_date_finished()
                )

    def _write_task(self, vals):
        task = self.env["project.task"].browse(self.res_id)
        new = {}
        if "date_start" in vals:
            new["planned_date_begin"] = vals["date_start"]
        if "date_stop" in vals:
            new["date_deadline"] = vals["date_stop"]
        if "hours" in vals:
            new["allocated_hours"] = vals["hours"]
        if "resource_id" in vals and vals["resource_id"] != self.resource_id.id:
            res = self.env["resource.resource"].browse(vals["resource_id"])
            if res and not res.user_id:
                raise UserError(self.env._("A task can only be planned on a person."))
            # replace the displayed assignee, keep the others
            commands = []
            if self.resource_id.user_id:
                commands.append(cmd.unlink(self.resource_id.user_id.id))
            if res.user_id:
                commands.append(cmd.link(res.user_id.id))
            new["user_ids"] = commands
        if new:
            task.write(new)

    def action_open(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "res_model": self.res_model,
            "res_id": self.res_id,
            "views": [[False, "form"]],
            "target": "new",
        }

    # ------------------------------------------------------------------
    # Background of the timeline: unavailability and daily load
    # ------------------------------------------------------------------
    @api.model
    def get_background(self, resource_ids, start, stop):
        """Return, for each resource of the visible window:

        - off: periods out of the working calendar (nights, weekends,
          public holidays, absences)
        - load: one cell per day with planned hours / capacity
        """
        start = fields.Datetime.to_datetime(start)
        stop = fields.Datetime.to_datetime(stop)
        if not resource_ids or (stop - start).days > MAX_DAYS:
            return {}
        # wide window: nights are noise, keep only off periods >= 1 day
        min_off = timedelta(hours=20 if (stop - start).days > 8 else 0)
        tz = ZoneInfo(self.env.user.tz or "UTC")
        # widen to full local days
        day0 = _aware(start).astimezone(tz).date()
        day1 = _aware(stop).astimezone(tz).date() + timedelta(days=1)
        start = datetime.combine(day0, time.min, tz)
        stop = datetime.combine(day1, time.min, tz)

        resources = self.env["resource.resource"].browse(resource_ids).exists()
        off = resources._get_unavailable_intervals(start, stop)
        work = resources._get_valid_work_intervals(start, stop)[0]
        items = self.search(
            [
                ("resource_id", "in", resources.ids),
                ("date_start", "<", stop.astimezone(UTC).replace(tzinfo=None)),
                ("date_stop", ">", start.astimezone(UTC).replace(tzinfo=None)),
            ]
        )
        result = {}
        for res in resources:
            slots = [(s, e) for s, e, _rec in work.get(res.id, [])]
            capacity = _by_day(slots, tz)
            load = defaultdict(float)
            for item in items.filtered(lambda i, r=res: i.resource_id == r):
                for day, hours in item._daily_load(slots, tz).items():
                    load[day] += hours
            result[res.id] = {
                "off": [
                    [fields.Datetime.to_string(s.astimezone(UTC)),
                     fields.Datetime.to_string(e.astimezone(UTC))]
                    for s, e, _rec in off.get(res.id, [])
                    if e - s >= min_off
                ],
                "load": [
                    self._load_cell(day, load[day], capacity.get(day, 0.0), tz)
                    for day in sorted(load)
                    if load[day] > 0.01
                ],
            }
        return result

    def _daily_load(self, slots, tz):
        """Hours of this item per local day, within the working time.

        A work order occupies its work center all along its planned
        period. A task with allocated hours spreads them evenly over the
        working time of its period (otherwise: full occupation).
        """
        start, stop = _aware(self.date_start), _aware(self.date_stop)
        daily = _by_day(_overlap(slots, start, stop), tz)
        if self.kind == "task" and self.hours:
            # working time of the whole task period, not only the visible one
            work = self.resource_id._get_valid_work_intervals(start, stop)[0]
            total = _hours((s, e) for s, e, _rec in work.get(self.resource_id.id, []))
            ratio = self.hours / total if total else 0.0
            daily = {day: hours * ratio for day, hours in daily.items()}
        return daily

    @api.model
    def _load_cell(self, day, load, capacity, tz):
        ratio = load / capacity if capacity else float("inf")
        if ratio > 1:
            level = "over"
        elif ratio >= WARN_RATIO:
            level = "warn"
        else:
            level = "ok"
        start = datetime.combine(day, time.min, tz).astimezone(UTC)
        return {
            "start": fields.Datetime.to_string(start),
            "stop": fields.Datetime.to_string(start + timedelta(days=1)),
            "load": round(load, 1),
            "capacity": round(capacity, 1),
            "percent": round(ratio * 100) if capacity else None,
            "level": level,
        }
