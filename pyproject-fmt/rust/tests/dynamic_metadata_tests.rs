use super::evaluate_full as evaluate;

#[test]
fn test_dynamic_metadata_order() {
    let start = indoc::indoc! {r#"
    [[tool.dynamic-metadata]]
    field = "version"
    provider = "scikit_build_core.metadata.regex"
    input = "src/mypackage/__init__.py"
    "#};
    let result = evaluate(start);
    insta::assert_snapshot!(result, @r#"
    [[tool.dynamic-metadata]]
    provider = "scikit_build_core.metadata.regex"
    field = "version"
    input = "src/mypackage/__init__.py"
    "#);
}

#[test]
fn test_dynamic_metadata_inline_order() {
    let start = indoc::indoc! {r#"
    [tool]
    dynamic-metadata = [{field = "version", provider = "scikit_build_core.metadata.regex", input = "src/mypackage/__init__.py"}]
    "#};
    let result = evaluate(start);
    insta::assert_snapshot!(result, @r#"
    [tool]
    dynamic-metadata = [
      { provider = "scikit_build_core.metadata.regex", field = "version", input = "src/mypackage/__init__.py" },
    ]
    "#);
}

#[test]
fn test_dynamic_metadata_after_scikit_build() {
    let start = indoc::indoc! {r#"
    [[tool.dynamic-metadata]]
    provider = "scikit_build_core.metadata.regex"
    field = "version"
    input = "src/mypackage/__init__.py"

    [tool.scikit-build]
    minimum-version = "0.9"
    cmake.version = ">=3.20"
    wheel.packages = [ "src/foo" ]
    "#};
    let result = evaluate(start);
    insta::assert_snapshot!(result, @r#"
    [tool.scikit-build]
    minimum-version = "0.9"
    cmake.version = ">=3.20"
    wheel.packages = [ "src/foo" ]

    [[tool.dynamic-metadata]]
    provider = "scikit_build_core.metadata.regex"
    field = "version"
    input = "src/mypackage/__init__.py"
    "#);
}

#[test]
fn test_dynamic_metadata_extra_fields_order_alphabetically() {
    let start = indoc::indoc! {r#"
    [[tool.dynamic-metadata]]
    provider = "scikit_build_core.metadata.regex"
    field = "version"
    foo = "bar"
    baz = "quux"
    "#};
    let result = evaluate(start);
    insta::assert_snapshot!(result, @r#"
    [[tool.dynamic-metadata]]
    provider = "scikit_build_core.metadata.regex"
    field = "version"
    baz = "quux"
    foo = "bar"
    "#);
}

#[test]
fn test_dynamic_metadata_multiple_preserved_order() {
    let start = indoc::indoc! {r#"
    [[tool.dynamic-metadata]]
    provider = "scikit_build_core.metadata.setuptools_scm"

    [[tool.dynamic-metadata]]
    field = "version"
    provider = "scikit_build_core.metadata.regex"
    input = "src/mypackage/__init__.py"
    "#};
    let result = evaluate(start);
    insta::assert_snapshot!(result, @r#"
    [[tool.dynamic-metadata]]
    provider = "scikit_build_core.metadata.setuptools_scm"

    [[tool.dynamic-metadata]]
    provider = "scikit_build_core.metadata.regex"
    field = "version"
    input = "src/mypackage/__init__.py"
    "#);
}
