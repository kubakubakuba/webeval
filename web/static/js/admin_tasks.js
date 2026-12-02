// admin_tasks.html: reordering the tasks (bootstrap-table with jQuery)
$(function () {
	$('#reorderable-table').bootstrapTable({ reorderableRows: true });
	$('#confirm-reorder').on('click', function () {
		var newOrder = $('#reorderable-table tbody tr').map(function () {
			return $(this).find('td:first').text().trim();
		}).get().join(';');
		postTo('/admin/reorder/' + newOrder);
	});
});
