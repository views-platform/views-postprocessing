# Cells labelled by where their deaths happen, not by GAUL's area rule

**Status:** disclosure note for the FAO delivery of December 2026 (#385). The list shipped in 1.5.2; the figures are the server-file measurement of 2026-12-17.
**Declared in:** `views_postprocessing/data/gaul_lookup_exceptions.csv` (frozen; changed only by a decision recorded on an issue).
**Applied by:** `scripts/apply_lookup_exceptions.py`. The lookup's stamp ends in `+exceptions@<digest of that file>`.
**Shares below are evidence, not part of the decision:** they live here only, so a better measurement updates this document without changing the lookup.

## What FAO should know

Every delivered grid cell carries a country, province and district. The rule is GAUL 2024's: each cell takes the unit that covers most of its area.

**Four cells are the exception.** Each sits on a border, most of its area lies in one country, and nearly all of its recorded deaths happen in the neighbouring one. The FAO API adds up cells by their label to build country and province totals. Under the area rule, those deaths would be counted for the wrong country. These four cells are labelled with the neighbour instead:

| cell | centre (lat, lon) | area rule gives | labelled as | labels copied from cell | recorded deaths in the cell* | of which in the new country | in the area-rule country | in a third country |
|---|---|---|---|---|---|---|---|---|
| 174669 | 31.25, 34.25 | Israel, Southern District | Palestine, Gaza Strip, district Gaza | 175389 | 37,667 | 34,863 (92.6%) | 1,042 (Israel) | 1,762 (Egypt) |
| 175108 | 31.75, −106.25 | United States, Texas, El Paso | Mexico, Chihuahua, district Juárez | 175107 | 22,458 | 22,458 (100%) | 0 | 0 |
| 176526 | 32.75, −117.25 | United States, California, San Diego | Mexico, Baja California, district Tijuana | 175806 | 16,289 | 16,288 (99.99%) | 1 | 0 |
| 176527 | 32.75, −116.75 | United States, California, San Diego | Mexico, Baja California, district Tijuana | 175807 | 2,884 | 2,884 (100%) | 0 | 0 |

\* UCDP deaths, January 1990 to October 2026, each counted for the country its event's own coordinates lie in. Measured by views-datafactory on 2026-12-17 on the server's event file of build v1.25.0. Over the delivered cells, that file's total equals the served store's (4,335,139). For the last three years (November 2023 to October 2026) the figures are: 174669, 26,809 deaths, 26,800 in Palestine and 9 in Israel; 175108, 2,389; 176526, 2,895; 176527, 275, all in Mexico.

**What the four cells change overall.** Across all 64,742 delivered cells, the number of deaths counted under a country other than the one their event lies in falls:
- from 254,814 to 179,364, for January 1990 to October 2026;
- from 48,696 to 16,346, for November 2023 to October 2026 (out of 631,061 deaths in that window).

The remaining misplaced deaths are in other border cells. They go away when country and province totals are counted from events (#384), not from cells.

## What this does and does not do

- All seven labels of each cell come from one real cell of the new unit, the "labels copied from" column. So **the district is the donor cell's district**, which does not cover the exception cell. For example, cell 176527 lies east of Tijuana but is labelled Tijuana.
- It moves **everything** in the cell to the new unit: recorded deaths and forecasts. That includes the original country's own deaths in the cell. The last two columns of the table say how much of each cell's recorded deaths belongs elsewhere; it moves with the rest.
- It is **not** a correction of GAUL and does not change GAUL's boundaries. The other 64,738 cells follow the area rule unchanged.
- It is temporary. Recorded deaths per country and province will later be counted from each event's own coordinates (#384, views-datafactory#839). After that, these exceptions affect only how forecasts are added up.

## Labels this delivery uses

The labels are the June 2026 build of the GAUL lookup, as in all deliveries since then. views-datafactory corrected its area rule in v1.24.0 (#383). The corrected labels are **not** in this delivery, by decision. They follow once country and province totals come from events.
