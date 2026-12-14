"""Run the InvoiceIQ benchmark generator from a source checkout."""

import sys
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from invoiceiq.demo.dataset import main

    main()
