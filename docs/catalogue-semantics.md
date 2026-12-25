# Catalogue semantics

Pandary deliberately separates several ways of describing a catalogue record. These
concepts answer different questions and must not collapse into one another merely
because they can all improve search.

## Record kind

A **record kind** (`NodeKind`) answers what kind of Pandary record this is and which
physical/workflow rules apply. Examples include Item, Book, Document, Room, Shelf, Box, and
other administrator-defined place/container archetypes.

Record kinds are not product categories. A printer and a wrench can both be Items;
a book remains a Book even when it belongs to a category such as Printed and written
materials. Models may choose only an existing active kind advertised by the workspace
and must not manufacture new kinds through classification output.

## Physical containment and counted groups

A record has one physical parent, and a container can be inside another container.
For example: `Home → Small room → Drawer → Album 01 → Stamp lot`. Moving the album
changes the location path of its contents without recreating their records. Place
types guide presentation; they do not impose parent-child type restrictions.

A record is a **container** when its kind suggests children (Box, Shelf, Room and
other place types) or when the record itself has been made one. A bag, toolbox or
bookcase photographed as an Item can become a container later without changing its
kind, category, properties, evidence or identity: switch on **Holds other things** on
the record, or let an assistant send `set_container`. Containers appear in Places and
in every move and capture destination list, on the web and on Android. A record that
holds others cannot stop being a container until its contents are moved out.
Assistants move records only into containers unless they explicitly promote the
destination in the same command.

On the web, Find offers three ways to move a record. Right-click a result, or use its
**⋯** button, and choose **Move to…** to search places, boxes and codes. On a wide
screen, drag a result onto a place in the **Places** sidebar; places themselves can
be dragged onto other places. Every move goes through the same strict catalogue
command as an assistant's, so archived destinations and moving a record inside itself
are refused, and the confirmation offers **Undo** while it is shown (pointing at it or
tabbing into it holds it open). Undo only reverses the latest move, and refuses if the
record has changed since, for example when the phone moved it meanwhile. The sidebar
also filters Find to whatever is inside the chosen place.

**Scan** in Find reads a Pandary label with the camera, or from a photo where the browser
has no camera or no permission, and opens the record it is on. **Scan a label** in the
Move window picks the destination the same way and still waits for the move to be
confirmed. A book's barcode searches for its ISBN and offers to add the book when no
record has it. A hand-held scanner that types and presses Enter works in the search
field. Browsers only allow the live camera over HTTPS. The pictures stay in the browser.

Select several records in Find to move, delete or edit them together. **Select all
matches** takes everything a Words search or plain filters find, up to 200 records,
which is as many as one change can reach. Words also finds titles that merely look like
the search (“Ladder” for “lamp”); those are left out and have to be ticked one by one. **Edit…** makes one kind of change at a
time: add, remove or replace categories, add or remove a tag or a collection
membership, or set or clear a property that every selected kind can have. The preview
runs the change without saving it and says how many records would change, already
match, or would lose a confirmed value. Setting a property fills only the records
without a confirmed value unless you ask to replace those too; a suggestion nobody has
reviewed counts as empty. The change is saved for all of the records or for none, and
is refused if one of them has changed since the preview. Tags and collections offer
**Undo**. Categories and properties do not, because a suggestion that was put back would
look as if somebody had confirmed it; the same goes for a tag that was only suggested.

Choose the detail that is useful. An album can be a complete record with photographs
and a description of its contents, with no separate stamp records. Adding page
locations or stamp records later keeps the same album identity and evidence. Details
in an album description help find the album; separate child records support finding,
counting and moving particular stamps or lots independently.

Use one record with a quantity for copies that should be managed together. Separate
records are useful when copies differ in condition, identification or location, or
need individual tracking. Several photographs of the same copies are evidence views,
not additional physical units. Keep page, row or pocket position in a property or a
precise note. A separate page location is optional when navigating within an album
needs that level of detail.

Create the album container separately before processing its contents. Capture page
photographs with that album as the destination; each capture initially creates one
record, even when it includes several photos. A reviewed split creates result records
in the capture's current location and archives the source capture while preserving
its original evidence. It does not turn the source into a retained container for the
results, and a record with live children cannot be split. Split results can use a crop
as their cover while retaining shared original evidence.

This supports page-by-page cataloguing, but does not provide an automatic whole-album
import with page numbering, cross-page copy reconciliation or individual stamp
identities. Identification and counts require review, especially when one group
appears in more than one photograph.

## Things made of other things

A hotend fitted in a printer, or three boards soldered into a sensor, are **parts**. A part
keeps its own record with its photos, properties and history. Its place is the thing it is
fitted in, so there is one answer to where it is: "Part of Temperature sensor, in Living
room".

On the web, tick the things in Find and choose **Make something…**, or open a record and
use **Add a part** or **Fit into…**. The phone has both under **More**, and they work
without a connection.

- Any thing can have parts; it need not be a container. Rooms, shelves and other fixed
  places have none. Parts are listed on the record of the thing, not among its contents,
  and they do not make it a place.
- **Take out** puts a part back where it was kept before. An ordinary move also ends the
  fitting. The thing remembers its earlier parts, with dates and where each one is now.
- **Replace…** takes one part out and fits another in one step. It asks what became of the
  old one.
- **Take apart** sends every part back and can archive the empty thing. An assistant that
  archives a thing as `taken_apart` is refused while parts are still fitted.
- One of a counted lot is taken from it: it becomes a record of its own with the same name,
  description, photos, categories, tags and properties, and the lot counts one fewer. The
  price, a loan, the minimum and what to buy stay with the lot. **Take some out…** does the
  same without fitting. Only a confirmed count makes a lot; what a model suggested does not.
  Only the server can do this, so the phone needs a connection for it.
- Parts stay in Find, so that a search shows both the spare and the one in use.
- Models never suggest a part. An assistant can fit one when it is asked to.

**Archive** asks what happened to a thing: worn out, thrown away, sold, given away or lost.
An answer is optional. Its parts are archived with it, and restoring it brings back the
ones that went with it.

What was paid for a thing and its parts adds up in the totals. While the whole is in use, a
resale value on it stands for its parts as well, so they are not counted twice.


## Requests

A capture, or a note added to a record, can be a **request**: words that say what to do. Tick
**This is a request** before you save. An assistant connected
[over MCP](mcp.md#prepare-what-somebody-asked-for) reads the words, listens to the recording,
looks at the photos and prepares a plan. Without such an assistant a request only waits: the
server's own model does not answer it, and does not identify the photo either.

The plan is at the top of Review, as one sentence. A part the assistant was not sure about is
shown with its photo, and **Another one** shows what else it could be. **Do it** carries out
all of it or nothing, under your name. **Not like this** sends it back with your words, or
drops the request; the photo and the words stay on their record.

The sentence is the assistant's; everything under it is the server's: the new name and place,
each part with its photo, and every other change with the record it is about. What is not listed
does not happen. If one of the records has changed since, or the plan would now reach another
one, nothing is done and the request goes back to the assistant. A plan cannot delete anything.

**Undo** takes back a plan made of moves, parts, new names, new records and archiving (a photo
that had no name keeps the one it was given), as long as nobody has changed one of its records
since. Other changes, such as a new property value, are taken back on the record.

Requests are not part of a [workspace export](export-format.md); the words are, as notes. When
a record is deleted for good, plans that name it are forgotten.

## Record codes

A **code** is a short, human handle for a record: `12`, `box_3` or `spare_cables`.
Write it on a box, say it to an assistant, or type it into search. The code belongs
to the record, so replacing a damaged sticker keeps it; labels print the record's
code above their permanent machine code.

Codes are unique in a workspace and compared without regard to case or Unicode
form. Letters, digits, `_`, `-` and `.` are allowed; spaces become `_`; at most 40
characters. Pandary can choose the next number (`1`, `2`, `3`), the next number for a
type (`box_1`, `shelf_2`, or `container_1` for a promoted item), or take a code you
choose. If that code is taken, the next free variant is used (`spare_cables2`,
`box2_2`) unless an exact code was required.

Changing or removing a code keeps the old one as a former code. Former codes still
find the same record and are never given to another record. In **Settings → Labels & printers → Codes**
owners and administrators choose the default style and whether new containers get a
code automatically. Existing containers are not given codes retroactively; assign
them on the record or through an assistant. Android shows and prints codes but does
not allocate them offline; a container created offline receives its code when it
syncs.

## Photo order

An album, specimen collection or any other record can have a saved photo sequence.
Open **Reorder photos** from Overview or Evidence, use the arrows or enter a
position, then save. Overview and the image preview follow that sequence. Reset
order restores the default sequence; choosing a cover remains independent.
The image preview fills the viewport, with translucent controls over the photo.
Use the side arrows or left/right arrow keys to navigate; a horizontal touch swipe
also changes photos while fitted. On touch screens, pinch to zoom or double tap
to zoom and fit. When zoomed, dragging pans the photo. Fit and zoom remain
available from the overlaid controls.

The order belongs to the record. Reordering shared photos on one split result does
not reorder another result. New photos append to a saved sequence, and removed
photos disappear from it. Original captures retain their evidence order and
processing image references. The Evidence tab continues to group originals by
capture, so recordings, transcripts and provenance stay together.

## Categories

A **category** is Pandary's curated hierarchical classification of what a thing is.
The current persistence/API model is named `Taxon`; the product should present this
concept as **Category** unless an expert/admin surface genuinely benefits from the
more technical term.

Examples:

- Electronics → Computers and peripherals → Printers
- Hardware and tools → Hand tools → Wrenches
- Printed and written materials → Books

Categories are workspace-owned information architecture. New workspaces should receive
a small useful seed tree, and owners/administrators can then create, rename, reorder,
reparent, archive, and restore categories without changing the stable identity of
existing assignments.

The default seed remains intentionally small. A larger household-oriented vocabulary is
available as explicit curated packs rather than being forced into every workspace.
Owners/administrators preview a pack's exact create/reuse/conflict plan before import;
imports use namespaced stable keys, are replay-safe, and stop on a renamed, reparented,
archived, legacy, or otherwise incompatible local identity instead of overwriting it.
Pack installation is provenance, not continuing vendor ownership: later workspace
lifecycle decisions remain authoritative.

An installed pack can be updated or removed in **Settings → Categories**, each after a
preview. An update only adds the categories that are new in the pack. A removal archives
the categories that nothing needs and keeps those that a record, a saved view, a
correction waiting for review or a remaining subcategory uses. Importing the pack again
brings back what its removal archived, and leaves alone what somebody archived by hand.
If the categories change after the preview, nothing is applied and the preview is shown
again.

Ordinary catalogue records should normally have one primary category path. Secondary
classifications can be represented, but the product does not encourage several competing
answers to the same broad-category question.

Category hierarchy must be structurally safe: no cycles, no cross-workspace parents,
and no silently duplicated sibling categories caused only by casing or Unicode
normalization. Archiving a category prevents new assignments but preserves historical
readability.

### Model behaviour

Models may **propose category assignments** but must not silently grow or reorganize the
workspace category tree. Processing receives the active category vocabulary, including
stable identifiers/keys and hierarchy, and should prefer an existing category. If no
reasonable match exists, the model may return an unmapped category suggestion for
review; accepting an item classification is distinct from accepting a taxonomy-schema
change.

Ordinary processing, review, lineage and reclassification can assign only an existing
active category, identified by its stable key. A path that the model made up stays visible
as evidence and never creates a category.

Categories are searchable and facetable. Selecting a parent category should naturally
include descendants. User-facing paths should render as a hierarchy, for example
`Electronics › Computers and peripherals › Printers`, rather than as ambiguous flat
labels.

## Display and search descriptions

The title and description help a person recognize a record. Prefer a specific title
and one or two concise descriptive sentences, retaining uncertainty that affects
identification. Verbatim inscriptions and transcripts remain evidence rather than
being copied wholesale into the display description.

The separate `search_description` helps retrieve the record by purpose, common names
and useful synonyms. Use natural language and evidence-supported functions rather
than a list of unrelated keywords. An infrared thermometer can be found by measuring
temperature even when that phrase is absent from its title.

Confidence is a proposal's estimate, not proof of identity. Visual resemblance alone
does not verify an exact product model or a material named tentatively in a recording.
Generated values retain their source and review state until explicitly reviewed.

## Properties

A **property** is a typed fact about a record: brand, colour, material,
dimensions, condition, identifiers, dates, and workspace-defined fields. Property
identity and values are versioned independently from category identity.

In **Settings → Categories → Properties**, owners and administrators can choose and
order each category's optional property suggestions and whether they also apply to
children. The editor shows those suggestions and already populated values first;
**More properties** exposes other applicable fields. Suggestions do not require values.
The API resolves active definition revisions and the nearest category's policy for
duplicate keys. Updates use the category revision and a caller-supplied operation UUID.
Retired properties disappear from suggestions while their existing values remain
readable. Seeding preserves customized policies and does not restore retired keys.

The starter categories share quantity, colour, material, condition and brand
where useful. Electronics also suggests model, part/serial number, storage and
battery capacity, voltage, power and connectors; Tools suggests size and power details;
Household suggests volume capacity; Clothing and accessories suggests size and care.
Brand, model and serial number describe different facts; brand also covers the
manufacturer. A capacity such as 1 TB belongs to a typed property with a unit rather
than an unstructured specification blob. Administrators can add further properties
without changing application code.

Books retain the separate work, edition and physical-copy model. Image processing can
propose an edition with title, ordered contributors and roles (including author, editor
and translator), publisher, partial publication year/date, languages and identifiers.
An ISBN is optional and must pass validation when supplied. Accepting or editing a book
binding changes an ordinary Item to Book and exposes its edition editor; rejection
keeps its original kind. Processing protects accepted bindings and reviewed values.
Year-only evidence stays a year; missing edition-specific details are not inferred.

Documents retain ordered page bodies, originals and revision history on one record.
New workspaces also seed the Documents category tree; existing workspaces may
explicitly import its pack. Accepting a document extraction selects the built-in
Document kind. User corrections and accepted text remain protected from model
replacement. See [document capture](document-capture.md) for routing, reading,
search, PDF and MCP contracts.

### Purchase date, price and resale value

Item, Book and Document records offer **Purchase price** and **Resale value**. Each
stores an exact decimal amount, an explicit three-letter currency code and its source
basis: **User-provided**, **From evidence**, or, for resale, **Estimate**. An optional
value date and notes retain context. Accepting a suggestion preserves that basis;
an accepted estimate remains visibly labelled as an estimate.

The same records offer **Purchase date**, a plain calendar date kept apart from the
price so that either can be known without the other. Find can filter it by range. The
web editors offer no separate value date on the purchase price; a date that is stored there
stays editable. Models set a purchase date only
from an exact date the user states or a receipt for the object shows, never from its
apparent age, and leave it out when only a year or month is known.

You can enter these values in the web record editor, Focus properties or the Android
property editor. The phone retains the complete structured value offline and queues
edits with the definition revision. For capture, a spoken or typed note such as
“I paid 249.99 PLN; please estimate its resale value in PLN” supplies the purchase
price and requests a resale estimate through native or passive MCP processing.
Generated suggestions follow the ordinary review flow and cannot replace a confirmed
value. Already-issued processing packets retain their frozen contracts.

Models must not invent a historical purchase price. They may estimate resale only
when explicitly requested and the currency is clear, retaining uncertainty and
condition in notes without claiming unsupported live market research. A receipt must
refer to the actual object; an invoice's face amount belongs to document metadata
and is not automatically the price of its paper record. Missing currencies and dates
remain missing. Zero is a valid amount and is distinct from clearing the property.

Amounts use non-negative decimal strings, with at most twelve integer digits and
four decimal places. There is no exchange-rate conversion and no numerical price filter.
Values describe the record; Pandary does not multiply or divide them by quantity.
Existing custom or retired definitions with these stable keys are preserved during
seeding and upgrade.

### Totals and the list for an insurer

**Values**, opened from Places or from a place, category or collection chosen in Find,
adds up both properties by place, category or collection. Each currency has its own sum,
and what was paid is never added to what a thing would fetch.

- Only confirmed values count. The page says how many records have a suggestion that
  waits for review, and how many of the counted values are estimates.
- A place includes itself and everything inside it.
- A record in several categories or collections counts in each of them, and once in the
  total. The page says so when it happens.
- Archived records and the Trash are left out, as are values without a readable amount
  and currency.

**Without** lists items, books and documents that have no value yet, and takes a price
beside each name. **List to print** shows every counted record by place with its photo,
record code, brand, model, serial number and purchase date, for the browser to print or
save as a PDF. **CSV** downloads the same records.

`GET /api/v1/catalogue/values` serves the totals and `GET /api/v1/catalogue/values/records`
the records.

### Due dates

Items have **Warranty until**, **Service every** and **Last serviced**; items and
documents have **Expires or best before**. They are ordinary properties that can be
filtered, renamed or retired. **Coming up**, linked from the home page and from Find on
the phone when something is due, lists the next 60 days and everything overdue. An ended
warranty leaves the list; an expired thing or a missed service stays until it is dealt
with. **Serviced today** sets the last service.

The next service is the last one plus the interval, or the purchase date plus the
interval while no service is recorded. A month end stays a month end: one month after
31 January is the last day of February. Only confirmed values count, and "today" is the
reader's own date. Models may suggest a printed expiry date or a warranty end that a
document states. They never estimate shelf life, work out a warranty from a purchase
date or invent a service interval. `GET /api/v1/catalogue/due` serves the list.

### Loans

Items, books, documents and boxes have **Lent to**, **Lent on** and **Due back**.
**Lend** on a record fills them in, on the web also for several selected records, and
**Returned** clears them. The place stays as it is, because it says where the thing
belongs. **Lent out**, opened from Places or Coming up on the web and from Find on the
phone, lists who has what and since when, by person. The web reads it from
`GET /api/v1/catalogue/loans`.

- The three properties are one loan. The `lend` and `return` commands replace or clear
  all of them together, so nobody ends up with another person's return date. Property
  forms leave **Lent to** and **Lent on** out, and the server refuses to change **Lent
  to** on its own while the record has loan dates.
- A merge keeps one loan whole: the kept record's, or else the one recorded last. Any
  other is listed as a difference.
- A property of your own that already used one of these keys for another type of value
  is left alone.
- **Due back** reminds even without a borrower, for a library book or anything else you
  have to give back. It stays under Coming up as overdue until it is cleared.
- Reminders carry the name of the record and leave out who has it.
- Models never suggest a loan.

The record's history keeps earlier loans.

### Stock and the shopping list

**Stock** on an item says how many you have, how many to **Keep at least**, and how many
**To buy** anyway. Below the minimum it is on the **Shopping list**, which opens from
Places and the home page on the web and from Find on the phone. **Used one** and **Add**
on the record, and **Bought** on the list, change the count.

- The count is the ordinary **Quantity**. It can go down to 0, and the record stays. A
  record nobody counted is one thing. A merge adds the counts up, with 0 as none. After
  a split the first part keeps **Keep at least** and **To buy**.
- "Keep at least 4" is satisfied with 4. The number to buy is what is missing up to the
  minimum, or **To buy** if that is more. What is added counts towards **To buy**.
- The `change_quantity` command says how many were used or added, not how many are left.
  Changes made at the same time, or on a phone without a connection, add up and never
  conflict. The dialog that sets the numbers themselves refuses to overwrite newer ones.
- Counts are whole numbers of one record. The same thing kept in two places is two
  records, each with its own minimum.
- Models suggest a count of 1 or more, and never a minimum or something to buy.

`GET /api/v1/catalogue/stock` serves the list. A notification channel can announce what
runs low, see [Notifications](notifications.md).

### Catalogue filters

Categories, record kinds and properties start with small workspace-specific defaults.
Owners and administrators can manage them in Settings. In **Settings → Properties**,
enable **Offer as a catalogue filter** to include a scalar property in the catalogue's
**Add property filter** picker. The defaults offer object type, quantity, domain,
colour, material, condition, brand, purchase date and the due-date properties; new
seeded scalar specifications also offer filters, except part/serial identifiers and
care instructions. Custom scalar
properties can be enabled when useful; changing this setting does not rewrite values.
Structured measurements, intervals and JSON properties currently have no filter
control.

The filter panel also offers kind, physical location, collection, category, record
state and tag. Location and category filters include descendants. The category filter
also has **No category** for records nobody and nothing has sorted yet, and **Only
suggested** for records whose category still waits for review. Text controls
suggest observed values from the selected context; you can still enter another value.
Tag filtering matches a whole tag name without case sensitivity. Property **Contains**
matches a literal substring without case sensitivity; **Equals** matches a complete,
case-sensitive text value. Number/date controls support inclusive lower and upper
bounds, and yes/no properties use a choice control. Add a number or date twice to set
both bounds. Every applied condition must match; empty property conditions are not
applied. Missing or incorrectly typed values do not match a typed property filter.

Numeric definitions can declare allowed units and a default in Properties settings.
The record editor and filter control offer those units. A missing unit uses the
declared default; filtering an ambiguous multi-unit definition requires an explicit unit.
Explicit units remain visible in record overviews, metadata and catalogue list cards.
Numeric comparisons match only the chosen unit: 1 TB and 1 GB are different values,
and this version performs no automatic conversion. Saved filter links retain the unit.
Processing schemas pin types, units and definition revisions before execution;
stale or invalid proposals produce explicit validation issues rather than silent loss.

Text, semantic and photo searches share these eligibility filters. Photo filters
reapply to the uploaded query while that search remains active; the query photo is
kept only in memory. Text search filters are preserved in the address so they can be
reloaded or shared.

**Save this search** gives the words, filters, scope and search method a name. The view
appears above the results for everyone in the workspace, holds no results of its own,
and always shows what matches now. Change the filters while a view is open to save them
over it or as a new one. Select an open view again to leave it. A workspace can have 50
views. A view that filters by a category, collection, place, kind or property that is
gone or no longer in use says so. It may find nothing then, but it never drops the
filter and shows everything instead. A search by
photo cannot be saved, because the photo is not kept.

Grid results keep the photo, title, location, short description and record state;
list results also show metadata chips.

## Tags

A **tag** is a lightweight free-form, many-to-many label for cross-cutting concerns that
do not belong in the curated category hierarchy. Examples include `needs repair`,
`fragile`, `sell`, `Alice`, or `take to office`.

Tags are intentionally easy to create. They do not imply parent/child structure,
schema, physical location, or one canonical answer to what an object is. Models may
suggest tags conservatively, subject to normal review/provenance rules, because adding
a tag does not mutate the workspace's category information architecture.

Usually omit tags that merely repeat a brand, colour, category or `object_type`
already represented by a structured property. A useful tag adds a cross-cutting
concern; an empty tag list is a valid classification result.

## Collections

A **collection** is an explicit virtual grouping: Grandpa's stamps, Poland, Pre-1950,
Loan equipment, or another user-maintained set. A record may belong to several
collections without changing its category or physical parent.

Collections answer **which set does this belong to?** Categories answer **what is it?**
Tags answer **what lightweight labels are useful?** Physical containment answers
**where is it?** These distinctions should remain visible in APIs, UI copy, prompts,
and search filters.

## Product rule of thumb

For a typical record:

- one record kind controls Pandary behaviour;
- one primary category gives the broad catalogue taxonomy;
- typed properties describe structured facts;
- zero or more tags describe free-form cross-cutting labels;
- zero or more collections describe deliberate virtual group membership;
- one physical parent path answers where the record is located; and
- an optional code gives the record a short handle to write, say or search.

When two mechanisms seem able to store the same fact, prefer the mechanism whose
question above most directly matches the user's intent rather than duplicating the
value across every searchable surface.
