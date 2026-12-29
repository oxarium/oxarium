# The builder's own sample of a new Rails app, with a job and a cache of its own: each has a place beside its tables. --own:
# with a Dockerfile that somebody has changed, so that a web server stands in front of it and its jobs are four processes more.
. builder/try/projects.d/rails.sh
text="hello from rails" also=("/up 200" "/style 200 answers 200" "/tell 200 has run: true" "/add 204" "/nothing 404")
# Those processes begin once it answers.
case $name in *--own) grows=1024 ;; esac
