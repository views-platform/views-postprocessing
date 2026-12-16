# Cells labelled by where their deaths happen, not by GAUL's area rule

**Status:** disclosure note for the FAO delivery of December 2026 (#385). Draft until Simon approves the list and the delivery.
**Declared in:** `views_postprocessing/data/gaul_lookup_exceptions.csv` (frozen; changed only by a decision recorded on an issue).
**Applied by:** `scripts/apply_lookup_exceptions.py`. The lookup's stamp ends in `+exceptions@<digest of that file>`.
**Shares below are evidence, not part of the decision:** they live here only, so a better measurement updates this document without changing the lookup.

## What FAO should know

Every delivered grid cell carries a country, province and district. The rule is GAUL 2024's: each cell takes the unit that covers most of its area.

**Four cells are the exception.** Each sits on a border, most of its area lies in one country, and nearly all of its recorded deaths happen in the neighbouring one. The FAO API adds up cells by their label to build country and province totals. Under the area rule, those deaths would be counted for the wrong country. These four cells are labelled with the neighbour instead:

| cell | centre (lat, lon) | area rule gives | labelled as | labels copied from cell | share of the cell's recorded deaths in the new unit* |
|---|---|---|---|---|---|
| 174669 | 31.25, 34.25 | Israel, Southern District | Palestine, Gaza Strip, district Gaza | 175389 | 35,053 of 37,855 (92.6%) |
| 175108 | 31.75, −106.25 | United States, Texas, El Paso | Mexico, Chihuahua, district Juárez | 175107 | 24,711 of 24,711 (100%) |
| 176526 | 32.75, −117.25 | United States, California, San Diego | Mexico, Baja California, district Tijuana | 175806 | 15,979 of 15,980 (99.99%) |
| 176527 | 32.75, −116.75 | United States, California, San Diego | Mexico, Baja California, district Tijuana | 175807 | 2,844 of 2,844 (100%) |

\* UCDP events counted by the province their own coordinates fall in, January 1990 to April 2026. Measured by views-datafactory on its local event file. To be replaced by the measurement on the server's event file before delivery.

## What this does and does not do

- All seven labels of each cell come from one real cell of the new unit, the "labels copied from" column. So **the district is the donor cell's district**, which does not cover the exception cell. For example, cell 176527 lies east of Tijuana but is labelled Tijuana.
- It moves **everything** in the cell to the new unit: recorded deaths and forecasts. That includes the original country's own deaths in the cell. The share column says how much belongs to the new unit; the rest moves with it.
- It is **not** a correction of GAUL and does not change GAUL's boundaries. The other 64,738 cells follow the area rule unchanged.
- It is temporary. Recorded deaths per country and province will later be counted from each event's own coordinates (#384, views-datafactory#839). After that, these exceptions affect only how forecasts are added up.

## Labels this delivery uses

The labels are the June 2026 build of the GAUL lookup, as in all deliveries since then. views-datafactory corrected its area rule in v1.24.0 (#383). The corrected labels are **not** in this delivery, by decision. They follow once country and province totals come from events.
