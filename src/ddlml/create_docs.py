"""Generate Markdown documentation from a loaded database model.

The model is a nested dict (database -> schema -> table -> column/constraint/
index). Two small helpers do the repetitive work:

  * ``_render_table`` turns a list of row-dicts into a Markdown table (or an
    "empty" message), replacing the old per-type print functions.
  * ``_write_page`` creates the parent directory and writes a list of Markdown
    lines, replacing the repeated mkdir/open/write boilerplate.
"""

from pathlib import Path
from typing import Any, TypedDict

from py_markdown_table.markdown_table import markdown_table

from .object_classes import (
    DDL_Dict,
    column_dict,
    constraint_dict,
    ddlml_dict,
    index_dict,
    schema_dict,
    table_dict,
)

NO_COMMENT = "No comment present"


class IncomingRef(TypedDict):
    """A single foreign key that points *at* a table, seen from the target."""

    schema: str
    table: str
    columns: list[str]
    target_columns: list[str]


# ``(schema, table)`` -> the foreign keys that reference it.
IncomingIndex = dict[tuple[str | None, str | None], list[IncomingRef]]


def _reference_link(
    current_schema: str, target_schema: str | None, target_table: str | None
) -> str:
    """Build a Markdown link to a referenced table's documentation page.

    Table pages live at ``<schema>/tables/<table>.md``. A same-schema target is
    a sibling page; a cross-schema target is reached by walking up to the
    ``database`` folder and back down into the other schema.
    """
    if target_schema == current_schema:
        path = f"{target_table}.md"
    else:
        path = f"../../{target_schema}/tables/{target_table}.md"
    return f"[{target_table}]({path})"


def build_incoming_index(database: DDL_Dict) -> IncomingIndex:
    """Map each referenced ``(schema, table)`` to the foreign keys that target it.

    Args:
        database: A loaded, reference-resolved database model.

    Returns:
        dict: ``(schema, table) -> [{schema, table, columns, target_columns}]``,
            one entry per incoming foreign key. Tables with no incoming
            references are absent from the mapping.
    """
    index: IncomingIndex = {}
    for schema in database.schemas:
        for table in schema.tables:
            for constraint in table.constraints:
                ref = constraint.references
                if ref is None:
                    continue
                index.setdefault((ref.schema_, ref.table), []).append(
                    {
                        "schema": schema.name,
                        "table": table.name,
                        "columns": list(constraint.columns),
                        "target_columns": list(ref.columns),
                    }
                )
    return index


def _render_table(
    rows: list[Any], keys: list[str], empty_message: str, emphasise: str | None = None
) -> str:
    """Render a full Markdown table from the set of dict elements.

    Args:
        rows (list): A list of dicts (columns, constraints, indexes, ...).
        keys (list): The the columns to display, in display order.
        empty_message (str): Text to be returned verbatim when ``rows`` is empty.
        emphasise (str | None, optional): The key whose value is wrapped in ``*...*``. Defaults to None.

    Returns:
        str: The rendered Markdown table.
    """

    if not rows:
        return empty_message

    formatted = []
    for row in rows:
        ordered = {
            key: (row[key] if isinstance(row, dict) else getattr(row, key))
            for key in keys
        }
        if emphasise is not None:
            ordered[emphasise] = f"*{ordered.get(emphasise)}*"
        formatted.append(ordered)

    try:
        table = markdown_table(formatted).set_params(row_sep="markdown", quote=False)
        result = table.get_markdown()
        assert isinstance(result, str)
        return result
    except ValueError as e:
        print(f"Could not render table for rows: {rows}")
        print(e)
        return ""


def _write_page(path: Path, lines: list[str]) -> None:
    """Write ``lines`` (one per element) to ``path``, creating parent dirs.

    Args:
        path (Path): The Path to which the file will be written.
        lines (list): A list of strings to be written to file.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n")


def columnPrint(columns: list[column_dict]) -> str:
    """Provide determininistic column ordering for Markdown.

    Args:
        columns (list[dict]): A list of column dictionaries (name, type, comment).

    Returns:
        str: The `columns` section of the markdown page for a table.
    """
    return _render_table(columns, ["name", "type", "comment"], "", emphasise="name")


def constraintPrint(constraints: list[constraint_dict], schema_name: str = "") -> str:
    """Print the `constraints` section of the Markdown pages.

    Foreign-key constraints gain a ``reference`` cell linking to the referenced
    table's documentation page (with the referenced columns); other constraint
    types leave that cell blank.

    Args:
        constraints (list): The constraint objects for a table.
        schema_name (str): The owning schema, used to build relative links.

    Returns:
        str: The `constraints` section, with deterministic ordering.
    """
    rows = []
    for c in constraints:
        reference = ""
        if c.references is not None:
            link = _reference_link(
                schema_name, c.references.schema_, c.references.table
            )
            reference = f"{link} ({', '.join(c.references.columns)})"
        rows.append(
            {
                "name": c.name,
                "type": c.type.value if c.type else "",
                "ddl": c.ddl or "",
                "reference": reference,
                "comment": c.comment,
            }
        )
    return _render_table(
        rows,
        ["name", "type", "ddl", "reference", "comment"],
        "This table has no constraints",
    )


def indexPrint(indices: list[index_dict]) -> str:
    """Print the `indexes` section of the Markdown pages.
    Args:
        indices (list[dict]): The dict rendering of the YAML input
    Returns:
        str: The `indexes` section, with deterministic ordering.
    """
    return _render_table(
        indices, ["name", "type", "ddl", "comment"], "This table has no index"
    )


# --------------------------------------------------------------------------- #
# Page metadata
# --------------------------------------------------------------------------- #
def _front_matter(title: str, description: str) -> str:
    """Build a YAML front-matter block with a page title and meta description.

    The description is whitespace-collapsed, truncated to a search-engine
    friendly length (~160 chars), and double-quotes are escaped so the YAML
    stays valid. MkDocs/Material expose these via ``page.title`` and
    ``page.meta.description`` (used for per-page ``<meta>`` and Open Graph tags).
    """
    text = " ".join((description or NO_COMMENT).split())
    if len(text) > 160:
        text = text[:157].rstrip() + "..."
    title = title.replace('"', '\\"')
    text = text.replace('"', '\\"')
    return f'---\ntitle: "{title}"\ndescription: "{text}"\n---\n'


# --------------------------------------------------------------------------- #
# Page writers
# --------------------------------------------------------------------------- #
def document_database(database: ddlml_dict, path: Path | str = Path("docs")) -> None:
    """Renders the documentation from YAML dictionary.

    Args:
        database (dict): A dict from the composite YAML file.
        path (Path, optional): Where should the markdown documentation be written?. Defaults to 'docs'

    Returns:
        None: Renders the documentation (no object output).
    """
    if isinstance(path, str):
        path = Path(path)
    database_proper: DDL_Dict = database.database
    # Note, this is where we hardcode the output as Path + "database"
    return database_page(database_proper, path / "database")


def database_page(database: DDL_Dict, path: Path) -> None:
    lines = [
        _front_matter(f"{database.name} database", database.comment),
        f"# {database.name}",
        f"Description:\n**{database.comment}**",
        "\n## Schemas",
    ]
    incoming_index = build_incoming_index(database)
    for schema in database.schemas:
        name = schema.name
        comment = schema.comment.strip()
        lines.append(f"* **[{name}](./{name}/index.md)**: *{comment}*")
        schema_page(schema, path / name, incoming_index)
    if not database.schemas:
        lines.append("This database has no schemas.")
    _write_page(path / "index.md", lines)


def schema_page(schema: schema_dict, path: Path, incoming_index: IncomingIndex) -> None:
    """Generate the list that renders the `schemas` page.

    Args:
        schema (dict): The dict object describing the schema.
        path (Path): The location to which the schema will be sent.
    """
    name = schema.name
    lines = [
        _front_matter(f"The {name} schema", schema.comment),
        f"# `{name}` Schema",
        f"Description:\n**{schema.comment.strip()}**",
        "\n## Tables\n",
    ]
    for table in schema.tables:
        if isinstance(table, list):
            lines.append("This schema contains no tables.")
        else:
            lines.append(f"* [{table.name}](tables/{table.name}.md)")
            incoming = incoming_index.get((schema.name, table.name), [])
            table_page(table, path / "tables", schema.name, incoming)
    # Write the schema page as the folder's index page so MkDocs (with the
    # navigation.indexes feature) collapses the "<schema>/" section and its
    # landing page into a single nav entry instead of a folder + child page.
    _write_page(path / "index.md", lines)


def _relationships(
    table: table_dict, schema_name: str, incoming: list[IncomingRef]
) -> str:
    """Build the Relationships body: outgoing References and incoming Referenced By."""
    references = []
    for c in table.constraints:
        if c.references is None:
            continue
        local = ", ".join(f"`{col}`" for col in c.columns)
        link = _reference_link(schema_name, c.references.schema_, c.references.table)
        refcols = ", ".join(f"`{col}`" for col in c.references.columns)
        references.append(f"* {local} → {link} ({refcols})")

    referenced_by = []
    for entry in incoming:
        link = _reference_link(schema_name, entry["schema"], entry["table"])
        srccols = ", ".join(f"`{col}`" for col in entry["columns"])
        tgtcols = ", ".join(f"`{col}`" for col in entry["target_columns"])
        referenced_by.append(f"* {link} ({srccols}) → {tgtcols}")

    return "\n".join(
        [
            "**References**\n",
            "\n".join(references) if references else "None.",
            "\n**Referenced By**\n",
            "\n".join(referenced_by) if referenced_by else "None.",
        ]
    )


def table_page(
    table: table_dict, path: Path, schema_name: str, incoming: list[IncomingRef]
) -> None:
    name = table.name
    lines = [
        _front_matter(f"{name} table", table.comment or ""),
        f"# {name}",
        f"Description:\n\n**{table.comment}**",
        "\n## Columns\n",
        columnPrint(table.columns),
        "\n## Constraints\n",
        constraintPrint(table.constraints, schema_name),
        "\n## Indexes\n",
        indexPrint(table.indexes),
        "\n## Relationships\n",
        _relationships(table, schema_name, incoming),
    ]
    _write_page(path / f"{name}.md", lines)
