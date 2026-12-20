## Rule-driven Book Sources

In addition to the built-in Python site plugins, the project supports describing a book source with a JSON rule: search, book details, table of contents, chapter content, pagination, and URL resolution are all rule-driven, so a new site can be added without changing code.

---

### Loading Locations

Rule files are loaded automatically from the following locations. **Later sources override earlier ones** when they use the same `site_key`:

| Location | Description |
| --- | --- |
| `novel_downloader/plugins/rule/builtin/*.json` | Sources shipped with the project |
| `./rules/*.json` | Custom sources in the working directory |
| `$NOVEL_RULES_DIR/*.json` | Directory specified by an environment variable |
| `<user config dir>/novel_downloader/rules/*.json` | Per-user private sources |

Rule files whose names start with `_` are skipped, which makes them suitable for templates and drafts.

The repository's [`rules/_example-template.json`](https://github.com/lingyi-ling/novel-downloader/blob/main/rules/_example-template.json) is an example template covering the basic fields. Because of the `_` prefix it is not loaded by default; copy it and remove the leading underscore to use it. Two further examples cover the advanced features: [`rules/_example-advanced-html.json`](https://github.com/lingyi-ling/novel-downloader/blob/main/rules/_example-advanced-html.json) (steps / fallback / preprocess / limits / pagination guards) and [`rules/_example-json-api.json`](https://github.com/lingyi-ling/novel-downloader/blob/main/rules/_example-json-api.json).

---

### Validation and Management

```bash
# List every rule source (--check also verifies that each one registers; fully offline)
novel-cli sources list --check

# Real network health probe: concurrent HEAD requests reporting latency and status
novel-cli sources list --probe

# Sort by latency, fastest first (implies --probe; unreachable sites go last)
novel-cli sources list --probe --by-latency

# Probe pacing: per-site timeout in seconds and concurrency
novel-cli sources list --probe --probe-timeout 3 --probe-concurrency 8

# Validate a single rule file
novel-cli sources check ./rules/_example-template.json

# Install into the user directory ($NOVEL_RULES_DIR, or the user config dir when unset); --force overwrites an existing file
novel-cli sources add ./my-site.json

# You can also install directly from an HTTP(S) URL; --name sets the file name (defaults to the URL's file name)
novel-cli sources add --url https://example.com/my-site.json --name my-site

# Uninstall a user source (built-in sources are protected and cannot be removed)
novel-cli sources remove my-site

# Search / download with a rule source
novel-cli search "斗破苍穹" -s biquge5r
novel-cli download --site biquge5r 0_143 --start 155832 --end 155835

# Scripted usage: results go to stdout as JSON; --first downloads the top-ranked result
novel-cli search "斗破苍穹" --json
novel-cli search "斗破苍穹" --first
```

`--json` disables interactive prompts and writes machine-readable results to stdout. Diagnostics such as tables and logs always go to stderr, so the output can be piped directly into `jq`. `--json` and `--first` cannot be used together.

`sources add` arguments: either the positional `path` (a local file) or `--url URL`; `--name NAME` sets the installed file name for a remote rule (without `.json`); `--force` overwrites an existing file.

What happens on a validation failure depends on the entry point: during automatic loading (search, download, `sources list`) a file that fails to parse (JSON syntax error, duplicate keys, unknown keys, missing required key, invalid regex, and so on) is skipped and a warning is logged; other sources are unaffected. `sources check` and `sources add` instead fail immediately with an error message and a non-zero exit code, so problems surface before installation. The exact validation rules are covered in the next section.

---

### Strict Validation

Rules go through a typo-guard validation pass at parse time; failing any check marks the document as invalid:

- **Duplicate keys**: a duplicate key within the same JSON object is an error instead of silently keeping the last value. A duplicate key is almost always a copy/paste or merge artifact, and keeping the last value hides the conflict from the author.
- **Unknown keys**: the top level and every section (`search` / `book` / `chapters` / `chapter` / `pages` / `resolve` / field) only accept the keys listed in this document; an unlisted key (typically a typo such as `prioroty`) is an error rather than being silently ignored.
- **Field names**: `search.fields` and `book.fields` only accept the field names the engine actually consumes; anything else is rejected.
- **Other checks**: missing required keys, type mismatches, invalid regular expressions, and control characters in headers are all reported at parse time instead of failing obscurely during a fetch.
- **Resource limits**: a rule file may be at most 1 MiB; a `fallback` chain is limited to 16 levels and `search.json_body` to 32; literal URL-template schemes must be `http` / `https` (relative paths are still allowed). See the [Rule DSL Reference](./rule-dsl.md).

JSON itself has no comment syntax. By convention, **keys starting with `_`** (such as `_comment`) are comments: they are ignored at any nesting level and exempt from validation, so they can hold notes; the repository's example template [`rules/_example-template.json`](https://github.com/lingyi-ling/novel-downloader/blob/main/rules/_example-template.json) uses `_comment` for its usage notes. Do not confuse the two underscore conventions: a *key* starting with `_` means that key is ignored, while a *file name* starting with `_` means the whole file is not loaded.

---

### Top-level Fields

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `site_key` | string | Yes | Unique site identifier; a purely numeric key is automatically prefixed with `n` |
| `site_name` | string | No | Display name; falls back to `site_key` when omitted |
| `base_url` | string | No | Site root URL, used for the `{base_url}` template variable |
| `encoding` | string | No | Page encoding, default `utf-8` |
| `format` | string | No | Default response format for the site: `html` (default) or `json`; each section can override it |
| `priority` | int | No | Source priority, default `200` |
| `hosts` | string[] | No | Links whose host matches one of these values are handled by this rule (together with `resolve`) |
| `headers` | object | No | Headers shared by all requests |
| `resolve` | object | No | Link resolution rules, see below |
| `limits` | object | No | Per-rule concurrency / interval / retry overrides, see [Rule DSL Reference](./rule-dsl.md) |

At least one of `book` and `chapter` must be provided.

> This section lists the common fields only. The full semantics and examples of the advanced keys (`limits`, `steps`, `fallback`, `preprocess`, `stop_when`, and others) are in the [Rule DSL Reference](./rule-dsl.md).

If the whole site uses AJAX/JSON endpoints, set `"format": "json"` at the top level instead of repeating it in `search` / `book` / `chapter` (a section-level value overrides the top-level one).

#### URL resolution: `hosts` + `resolve` (paste a link to download)

A rule source can support "paste a book page link and download" just like a built-in site: `novel-cli download <URL>`, `novel-cli follow add --url`, the `url` field of `POST /api/v1/tasks`, and the desktop/Android paste-a-link flows all call `book_url_resolver`; hosts without a built-in extractor fall through to the rule registry.

* `hosts`: the **exact host names** to claim (lower-cased on load; no suffix matching — list both `www.example.com` and `example.com` when you need both).
* `resolve.book` / `resolve.chapter`: Python regexes extracting `book_id` (and `chapter_id` for a chapter link) from the normalised URL path; capture group 1 is `book_id` and group 2 of `chapter` is `chapter_id`; `chapter` is tried before `book`.
* Built-in extractors win: if `hosts` names a host already claimed by a built-in site, only the built-in extractor runs and rule sources are not consulted.
* `search.book_id_regex` only extracts a book ID from a search result link; it has nothing to do with URL resolution.
* A chapter link contributes only its `book_id` and downloads the whole book; it does not become an implicit `--start`.

See [Rule DSL Reference § `resolve`](./rule-dsl.md#resolve-link-resolution) for the full field semantics, matching rules and an example.

---

### search: Search

| Field | Type | Default | Description |
| --- | --- | --- | --- |
| `url` | string | — | Search page URL, required |
| `method` | string | `GET` | `GET` or `POST` |
| `data` | object | `{}` | POST form body; values support template variables |
| `json_body` | object | empty | POST JSON body (sets `Content-Type: application/json` automatically); string values support template variables and it is mutually exclusive with `data` |
| `format` | string | inherited | Response format for this section, overriding the top-level `format` |
| `headers` | object | `{}` | Headers specific to this section |
| `item` | string | empty | Selector for a result item; leave empty to treat the whole page as one result |
| `fields` | object | `{}` | Field extraction rules; key meanings are listed below |
| `book_id_regex` | string | empty | Regex that extracts the book ID from the book URL, matched with `search` semantics |
| `book_id_group` | int | `1` | Capture group index for `book_id_regex` |
| `priority` | int | `200` | Ranking weight for this result; the N-th result gets N added |
| `single_result_fallback` | bool | `false` | When `item` matches nothing, treat the whole page as one result; see the [Rule DSL Reference](./rule-dsl.md) |

Available keys in `fields`: `title` / `url` / `cover` / `author` / `latest` / `update` / `word`; any other name is rejected at validation time (except `_`-prefixed comment keys). `url` is required; entries missing it are discarded.

---

### book: Details and Table of Contents

| Field | Type | Default | Description |
| --- | --- | --- | --- |
| `url` | string | — | Book detail page URL template, required |
| `fields` | object | `{}` | Detail fields; allowed names: `book_name` / `author` / `cover_url` / `update_time` / `summary` / `summary_brief` / `serial_status` / `word_count` / `tags`; anything else is rejected |
| `chapters` | object | — | Table-of-contents rules, required |
| `pages` | object \| string | empty | Table-of-contents pagination rules |
| `format` | string | inherited | Response format for this section, overriding the top-level `format` |
| `headers` | object | `{}` | Headers specific to this section |

`chapters`:

| Field | Type | Default | Description |
| --- | --- | --- | --- |
| `item` | string | — | Selector for chapter list items, required |
| `title` | field | `{"attr": "text"}` | Chapter title extraction rule |
| `url` | field | `{"attr": "href"}` | Chapter link extraction rule |
| `id_regex` | string | empty | Regex that extracts the chapter ID from the link; when omitted, the link filename without its extension is used |
| `id_group` | int | `1` | Capture group index for `id_regex` |
| `volume_name` | string | `正文` | Volume name assigned to these chapters |
| `is_desc` | bool | `false` | Set to `true` when the site lists newest chapters first: the merged list is reversed once as a whole |
| `container` | string | empty | Used with `preprocess`: take this node's inner HTML as the rewrite input |
| `preprocess` | step[] | `[]` | HTML rewrite chain applied before parsing the chapter list; see the [Rule DSL Reference](./rule-dsl.md) |

---

### chapter: Body Text

| Field | Type | Default | Description |
| --- | --- | --- | --- |
| `url` | string | — | Chapter page URL template, required |
| `content` | field | `{"selector": "body"}` | Body extraction rule |
| `title` | field | empty | Chapter title extraction rule |
| `replace` | `[string, string][]` | `[]` | Replacements applied in order |
| `drop` | string[] | `[]` | Any line matching one of these regexes is removed entirely |
| `pages` | object \| string | empty | Chapter pagination rules |
| `format` | string | inherited | Response format for this section, overriding the top-level `format` |
| `headers` | object | `{}` | Headers specific to this section |
| `container` | string | empty | Used with `preprocess`: take this node's inner HTML as the rewrite input |
| `preprocess` | step[] | `[]` | HTML rewrite chain applied before parsing the body; see the [Rule DSL Reference](./rule-dsl.md) |

---

### pages: Pagination

```json
"pages": { "url": "{base_url}/book/{book_id}/index_{page}.html", "start": 2 }
```

| Field | Type | Default | Description |
| --- | --- | --- | --- |
| `url` | string | — | Page URL template, required |
| `start` | int | `2` | First page number |
| `max_pages` | int | empty | When set, fetch pages `start` through `max_pages` unconditionally instead of relying on the "next-page link exists" heuristic |
| `stop_when` | string | empty | Regex (with `re.S`); when it matches the current page body, pagination stops (that page is kept) |
| `loop_guard` | bool | `true` | Stop on a repeated URL or identical response body, preventing self-referencing link loops |

A string shorthand is also accepted. By default, fetching starts at `start` and continues while **the next-page link is still present in the current page's HTML**, up to 50 extra pages. JSON endpoints usually do not link to the next page in the response body; use `max_pages` for those sites. Table-of-contents pages are deduplicated by chapter link and merged; chapter pages are concatenated in order.

---

### field: Field Extraction

A `field` can be a string (equivalent to `{"selector": "..."}`) or an object:

| Key | Type | Default | Description |
| --- | --- | --- | --- |
| `selector` | string | empty | Selector; leave empty to use the current node directly |
| `attr` | string | `text` | Value extraction mode, see below |
| `regex` | string | empty | Applies one more regex extraction to the extracted value (multiline matching) |
| `group` | int | `1` | Regex capture group; falls back to the whole match when the index is out of range |
| `multi` | bool | `false` | Whether to collect every match (returns an array) |
| `replace` | `[string, string][]` | `[]` | Replacements applied in order |
| `default` | string | empty | Fallback value when no node matches |
| `steps` | step[] | `[]` | Post-processing chain, run after `regex` / `replace` |
| `fallback` | (string \| field)[] | `[]` | Selector fallback chain, tried in order when the primary selector is empty |

See the [Rule DSL Reference](./rule-dsl.md) for the execution order, inheritance rules and available expressions of `steps` / `fallback`.

The `selector` syntax depends on the section's `format`:

- **HTML (default)** — two syntaxes:
  - **CSS selectors**: `.list`, `div#content`, `meta[property='og:image']`
  - **XPath**: starts with `/`, `./`, or `(`, for example `//div[@class='item']`, `(//div[@class='item'])[2]`
- **JSON** (`"format": "json"`) — dot paths, see the "JSON / AJAX endpoints" section below

`attr` values:

| Value | Meaning |
| --- | --- |
| `text` | Concatenate all text inside the node (no separator); in JSON mode, the value itself |
| `inner_text` | Join the node's text by line (suitable for body text, preserving paragraphs); in JSON mode, arrays are joined with `\n` only when the whole match is an array — an array in the last path segment is expanded first, and only its first element is used |
| `html` | The node's HTML source; in JSON mode, equivalent to `text` |
| Any other string | Read as an HTML attribute name, such as `href` / `src` / `content`; in JSON mode, read as an object key |

---

### Template Variables

| Variable | Available in | Description |
| --- | --- | --- |
| `{base_url}` | URLs, `headers` values of the book/chapter sections | Site root URL (trailing `/` removed) |
| `{book_id}` | URLs, `headers` values of the book/chapter sections | Book ID |
| `{chapter_id}` | URLs, `headers` values of the book/chapter sections | Chapter ID |
| `{page}` | Pagination URLs, `data` / `json_body` values | Page number |
| `{keyword}` | Search URLs, `data` / `json_body` values | Search keyword, URL-encoded |
| `{raw_keyword}` | Search URLs, `data` / `json_body` values | Search keyword as-is |

Unrecognized `{...}` placeholders are kept as-is and are not replaced. In `json_body`, templates only apply to string values.
Top-level `headers` are sent verbatim without rendering; only the `headers` of the book/chapter sections are rendered.
Search `data` / `json_body` only understand `{keyword}` / `{raw_keyword}` / `{page}`; other placeholders are left untouched.

---

### JSON / AJAX Endpoints

After setting `format` to `json`, each section's `selector` becomes a dot path and can parse JSON returned by AJAX endpoints directly.

| Syntax | Meaning |
| --- | --- |
| `data.list` | Read the `list` key of the `data` object; if the result is itself an array, it is expanded into its elements |
| `data.list[0]` | Explicit index access (no automatic expansion with this syntax) |
| `data.list[*]` | Expand every element of the array |
| `data.list.title` | Read `title` from each array element (implicit expansion over arrays) |
| `$.data.total` | A leading `$` and `.` may be omitted |

If a path ends at an array without an explicit index, it is expanded. This is exactly the form an `item` selector should use (`"item": "data.list"` yields each entry in the list, not the list itself).

Example (search via a POST JSON endpoint; details and body remain HTML):

```json
{
  "site_key": "demo-json",
  "base_url": "https://api.demo.example",
  "format": "html",

  "search": {
    "url": "https://api.demo.example/search",
    "method": "POST",
    "format": "json",
    "json_body": {"kw": "{raw_keyword}", "page": "{page}"},
    "item": "data.list",
    "fields": {
      "title": {"selector": "name", "attr": "text"},
      "url": {"selector": "url", "attr": "text"},
      "author": {"selector": "author", "attr": "text"},
      "cover": {"selector": "coverUrl", "attr": "text"}
    }
  },

  "book": {
    "url": "{base_url}/book/{book_id}.html",
    "fields": {
      "book_name": {"selector": "h1", "attr": "text"},
      "tags": {"selector": "span.tag", "attr": "text", "multi": true}
    },
    "chapters": {
      "item": "div.list a",
      "title": {"attr": "text"},
      "url": {"attr": "href"}
    }
  },

  "chapter": {
    "url": "{base_url}/read/{book_id}/{chapter_id}.html",
    "content": {"selector": "div#content", "attr": "inner_text"}
  }
}
```

For paginated JSON endpoints, the response usually does not link to the next page, so use `max_pages` in `pages`:

```json
"pages": {"url": "https://api.demo.example/book/{book_id}?page={page}", "start": 2, "max_pages": 20}
```

---

### Built-in Examples

`biquge5r.json` is a complete, working built-in source that can serve as a starting point for new rules; `rules/_example-template.json` covers the basic fields (including JSON-mode syntax); `rules/_example-advanced-html.json` and `rules/_example-json-api.json` demonstrate the advanced HTML features and the JSON endpoint style respectively.

---

### Known Limitations

- JSON mode for rule sources only **extracts values**; it does not include logic or scripts. Endpoints that require signatures, encryption, or complex computations should still be implemented as Python plugins.
- Request rate is controlled by the client configuration by default (see [Configuration](./configuration.en.md)); an individual source can override concurrency / interval / retries with the top-level `limits` object (see the [Rule DSL Reference](./rule-dsl.md)).
- Table-of-contents and chapter pagination fetch at most 50 extra pages (the `max_pages` limit is subject to the same cap).
- Mirror-site availability can fluctuate; if a search returns nothing, try another source.