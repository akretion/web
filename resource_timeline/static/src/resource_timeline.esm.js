/**
 * Timeline view of resource.timeline: the web_timeline view, plus
 * background cells for unavailability and daily load of each resource.
 */
// base classes of the OCA web_timeline view, extended below
import {TimelineRenderer} from "@web_timeline/views/timeline/timeline_renderer.esm";
import {TimelineView} from "@web_timeline/views/timeline/timeline_view.esm";
// helper that keeps only the result of the last call (drop stale RPCs)
import {KeepLast} from "@web/core/utils/concurrency";
// translation function
import {_t} from "@web/core/l10n/translation";
// registry where view types are declared
import {registry} from "@web/core/registry";
// luxon DateTime -> "YYYY-MM-DD HH:MM:SS" in UTC, as the server expects
import {serializeDateTime} from "@web/core/l10n/dates";

// luxon is a global library shipped with Odoo
const {DateTime} = luxon;

// Server UTC string -> JS Date
function parseUTC(value) {
    return DateTime.fromSQL(value, {zone: "utc"}).toJSDate();
}

export class ResourceTimelineRenderer extends TimelineRenderer {
    // setup() is the Owl constructor-like hook of a component
    setup() {
        // keep everything the parent renderer prepares
        super.setup();
        // used to ignore background answers arriving after a newer request
        this.bgKeepLast = new KeepLast();
    }

    // called once, when the vis.js timeline object is created
    init_timeline() {
        // parent creates this.timeline
        super.init_timeline();
        // vis.js event: fired at the end of a pan / zoom
        this.timeline.on("rangechanged", () => this.loadBackground());
    }

    // called each time records are (re)loaded
    async on_data_loaded(records, adjust_window) {
        // parent sets groups (rows) and items (bars)
        await super.on_data_loaded(records, adjust_window);
        // then add the background cells for the visible window
        await this.loadBackground();
    }

    async loadBackground() {
        // vis.js timeline object
        const timeline = this.timeline;
        // nothing to do before the timeline exists
        if (!timeline) {
            return;
        }
        let background = [];
        // background only makes sense when rows are resources
        if (this.model.last_group_bys[0] === "resource_id") {
            // row ids = resource ids (-1 is the "unassigned" row)
            const resIds = timeline.groupsData.getIds().filter((id) => id > 0);
            // visible period
            const {start, end} = timeline.getWindow();
            // RPC to the python method, wrapped to drop stale answers
            const data = await this.bgKeepLast.add(
                this.orm.call("resource.timeline", "get_background", [
                    resIds,
                    serializeDateTime(DateTime.fromJSDate(start)),
                    serializeDateTime(DateTime.fromJSDate(end)),
                ])
            );
            // convert the answer to vis.js background items
            background = this.toBackgroundItems(data);
        }
        // current bars, without the previous background cells
        const items = timeline.itemsData.get({
            filter: (item) => item.type !== "background",
        });
        // replace all items: bars + new background
        timeline.setItems(items.concat(background));
    }

    toBackgroundItems(data) {
        const result = [];
        // data = {resource_id: {off: [[start, stop]], load: [cell]}}
        for (const [resId, vals] of Object.entries(data)) {
            // row of the resource
            const group = Number(resId);
            // grey periods: out of the working calendar
            vals.off.forEach(([start, stop], i) => {
                result.push({
                    // string id: never collides with record ids
                    id: `bg_off_${group}_${i}`,
                    group,
                    // vis.js: drawn behind the bars, full row height
                    type: "background",
                    start: parseUTC(start),
                    end: parseUTC(stop),
                    className: "o_rt_off",
                });
            });
            // colored day cells: planned load vs capacity
            vals.load.forEach((cell, i) => {
                result.push({
                    id: `bg_load_${group}_${i}`,
                    group,
                    type: "background",
                    start: parseUTC(cell.start),
                    end: parseUTC(cell.stop),
                    // o_rt_ok / o_rt_warn / o_rt_over (see scss)
                    className: `o_rt_load o_rt_${cell.level}`,
                    // text shown in the cell
                    content: cell.percent === null ? `${cell.load}h` : `${cell.percent}%`,
                    // tooltip
                    title: _t("%(load)sh planned / %(capacity)sh available", {
                        load: cell.load,
                        capacity: cell.capacity,
                    }),
                });
            });
        }
        return result;
    }
}

// same view as web_timeline, with our renderer
// (double-click: web_timeline opens the quick-edit form in a dialog,
// thanks to event_open_popup="true" in the arch)
export const ResourceTimelineView = {
    ...TimelineView,
    Renderer: ResourceTimelineRenderer,
};

// usable with js_class="resource_timeline" on a <timeline> arch
registry.category("views").add("resource_timeline", ResourceTimelineView);
