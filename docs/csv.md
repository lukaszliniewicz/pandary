# CSV files

## Export records to a spreadsheet

In **Find**, search or filter until the list shows what you want, then choose **Export CSV**
above the results. The file has every record that matches, including those not loaded yet,
with one row per record. Any member of the workspace can export.

With a Smart or Meaning search, the file has what a Words search finds for the same text.
Matches by meaning are a ranking without an end, so there is no complete list to export.

| Column | Holds |
|---|---|
| `ID` | The record's permanent ID |
| `Code` | Its record code, if it has one |
| `Name`, `Description` | What Pandary shows, including AI suggestions |
| `Kind` | For example Item, Book or Place |
| `Place` | Where it is, outermost place first: `House > Garage > Shelf 1` |
| `Category` | The full path: `Equipment > Tools`. Several are separated by `; ` |
| `Tags`, `Collections` | Separated by `; ` |
| Properties | One column each: every property in use, or the ones you choose |
| `<property> unit`, `<property> currency` | Beside a property whose values have a unit, or a price |
| `Created`, `Updated`, `Archived` | UTC times |
| `Unreviewed` | The columns of this row whose value nobody has checked yet |

Archived categories and collections are left out, as in Find.

If a property has a value somebody has checked, suggestions for it are left out. Two columns
that would have the same name carry the property's key in brackets.

The file is UTF-8 with commas. Where a spreadsheet expects semicolons, as Excel does in much
of Europe, open the file through its text import and choose the comma.

Text that a spreadsheet could run as a formula, such as `=SUM(A1)` or `-5 screws`, starts
with an apostrophe. Real numbers do not.

Photos, notes, recordings, document text and book details such as authors are not in the
CSV. The [workspace export](export-format.md) has them.

The same file is available at `GET /api/v1/export/records.csv`. It takes the filters of
`GET /api/v1/catalogue` and `properties`, once for each property key. `valued=true` leaves
only the records with a confirmed purchase price or resale value.

## Import a list

Owners and administrators can turn a CSV file into records under **Settings → Import &
export → Bring in a list**.

1. Choose the file. Pandary works out its encoding and separators and suggests what each
   column holds.
2. Match the columns. Only **Name** is required. A column you leave out is ignored.
3. Choose what may be added on the way: places, categories and collections that do not exist
   yet. Tags are always added.
4. **Check the list** shows what would happen, row by row, and saves nothing.
5. **Import** adds everything at once. If one row is wrong, nothing is added.

Every new record gets the tag you see on the screen, which is different for each import. With
it you can find the whole import later, for example to delete it.

### What a row can hold

| Column | Accepts |
|---|---|
| ID | Lets Pandary recognise the row when you import the file again. No other list you import may use the same IDs, so leave out a column that only counts 1, 2, 3 |
| Name | Required |
| Kind | The name or key of a kind. Empty means Item |
| Place | A path, outermost first: `House > Garage > Shelf 1`. It can name other rows of the file, in any order |
| Category | A full path, such as `Equipment > Tools`, or a name: the top-level category, or else the only one called that. Separate several with `;` |
| Tags, Collections | Separate several with `;` |
| Code | Must follow the code rules and be unused. New containers without one follow your code settings |
| Number | `12.5`, or `12,5` if you say so. No thousands separators |
| Text property | Up to 2,600 bytes, about 2,500 letters. Longer text fits in the description |
| Date | `2026-12-22` or `22.12.2026` |
| Yes or no | `yes`/`no`, `true`/`false` or `1`/`0` |
| Price | The amount, with a second column for the currency, such as `USD` |

In a place or category, `>` always separates two levels, so a name that contains it cannot
be used there.

Values you import count as checked, as if you had typed them. An empty cell sets nothing.

### Importing the same file again

A record that is already in the workspace is left alone, even if the file has other values
for it, and one you deleted stays deleted. So you can add rows to a file and import it again.
Rows without an ID are recognised by their contents: change one and it becomes a new record.
The check warns you when a new row has the name and place of a record you already have.

### Limits

For each file: 2,000 rows, 100 columns, 5 MB, 2,000 new places and 1,000 new tags. A cell
holds 20,000 characters at most, and a place or category has 30 levels at most. Split a
longer list into several files.

A CSV exported from Pandary can be imported into another workspace. Photos, notes and
recordings are not part of it, and neither are properties that hold structured data other
than prices.

The same check and import are available at `POST /api/v1/import/records`, with `dry_run=true`
or `dry_run=false`. Integration tokens cannot use it.
