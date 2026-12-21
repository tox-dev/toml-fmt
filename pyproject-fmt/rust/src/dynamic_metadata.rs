use common::sections;
use toml_doc::Document;

const KEY_ORDER: &[&str] = &["provider", "field"];

pub fn fix(document: &mut Document<'_>) {
    for section in sections::named(document, "tool.dynamic-metadata") {
        sections::reorder_keys(&mut section.entries, KEY_ORDER);
    }
    // an entry written inline as dynamic-metadata = [{...}] is the same entry, so it gets the same key order.
    sections::reorder_array_tables_at(document, &sections::parse_name("tool.dynamic-metadata"), KEY_ORDER);
}
