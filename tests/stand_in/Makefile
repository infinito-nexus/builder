.SILENT:
STAND_IN_ENDS ?= pass

.PHONY: test
test:
	cp $(inventory)/hosts.yml $(inventory)/group_vars/all.yml $(STAND_IN)/
	mv $(STAND_IN)/all.yml $(STAND_IN)/inventory.yml
	mkdir roles
	cp -r "$$(sed -n 's/^ *url: //p' $(STAND_IN)/inventory.yml)/$$(sed -n 's/^ *path: //p' $(STAND_IN)/inventory.yml)" roles/
	find roles -type f >$(STAND_IN)/roles
	pwd >$(STAND_IN)/folder
	env >$(STAND_IN)/environment
	git rev-parse HEAD >$(STAND_IN)/head
	touch build.stamp
	echo changed >>Makefile
	git config user.name changed
	if [ $(STAND_IN_ENDS) = never ]; then sleep 600 & echo $$! >$(STAND_IN)/child; wait; fi
	[ $(STAND_IN_ENDS) != fail ]
