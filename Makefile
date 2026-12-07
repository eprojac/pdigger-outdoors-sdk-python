# make test   the tests in Docker, with no network: format, lint, types, tests at 100 % coverage, the documents' code
#             (make test DOCKER_BUILD_FLAGS=--no-cache rebuilds the image from nothing)
# make check  the same in your own environment (pip install -r requirements-test.txt first)
# make clean  remove caches and coverage data

IMAGE := pdigger-outdoors-sdk-python-test
DOCKER_BUILD_FLAGS ?=
DOCKER_RUN_FLAGS ?=

.PHONY: test image check clean

test: image
	docker run --rm --network none $(DOCKER_RUN_FLAGS) $(IMAGE)

image:
	docker build $(DOCKER_BUILD_FLAGS) -t $(IMAGE) -f Dockerfile.test .

check:
	sh tools/test.sh

clean:
	rm -rf .mypy_cache .ruff_cache .pytest_cache .coverage .coverage.* htmlcov dist build
	find . -name __pycache__ -type d -prune -exec rm -rf {} +
