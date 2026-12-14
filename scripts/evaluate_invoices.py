"""Run the structured invoice benchmark from the source checkout."""

import sys
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from invoiceiq.demo.evaluate_invoices import main

    main()
