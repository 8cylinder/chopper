from importlib.metadata import version as package_version

project = "chopper"
author = "Sheldon McGrandle"
release = package_version("chopper")

extensions = ["myst_parser", "sphinx_click"]
source_suffix = {".rst": "restructuredtext", ".md": "markdown"}
root_doc = "cli"
exclude_patterns = ["_build"]

man_pages = [
    (
        "cli",
        "chopper",
        "Split combined source files into separate outputs",
        ["Sheldon McGrandle"],
        1,
    )
]
