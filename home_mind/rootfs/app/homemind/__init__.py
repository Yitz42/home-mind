"""Home Mind: a brain for small models, living on Home Assistant."""
import os

# read by numpy's BLAS when numpy is first imported: one thread per call. The matrices here are small (one question, a
# few passages), and BLAS splitting each over every core took longer than one core does; rerank.py puts whole groups of
# passages side by side instead (0.82). A value set in the environment stays.
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
