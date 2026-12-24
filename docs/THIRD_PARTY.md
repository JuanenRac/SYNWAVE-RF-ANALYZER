# Third-party software

The repository carries no code of others. The Python package needs this one at run time; it is installed by the package manager and is not part of the packages built here.

| Package | Used for | Licence |
|---|---|---|
| [NumPy](https://numpy.org/) 1.26 or later | Fourier transforms, filters and the array work of the FM, RDS, spectrum and DAB measurements | BSD-3-Clause (its binary wheels carry further notices of the libraries inside them) |

It is declared in `pyproject.toml`, so the component list of SYNWAVE-INFRA (`sbom.py`) includes it.

The C++ part uses only the standard library.
