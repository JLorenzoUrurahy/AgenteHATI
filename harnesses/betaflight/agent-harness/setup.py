from setuptools import setup, find_namespace_packages

setup(
    name="cli-anything-betaflight",
    version="1.0.0",
    description="Agent-usable CLI to configure Betaflight flight controllers (USB serial or SITL)",
    packages=find_namespace_packages(include=["cli_anything.*"]),
    package_data={"cli_anything.betaflight": ["skills/*.md", "README.md"]},
    install_requires=[
        "click>=8.0,<9",
        "prompt-toolkit>=3.0,<4",
        "pyserial>=3.5,<4",
    ],
    extras_require={"test": ["pytest>=8,<10"]},
    entry_points={
        "console_scripts": [
            "cli-anything-betaflight=cli_anything.betaflight.betaflight_cli:main",
        ],
    },
    python_requires=">=3.10",
)
