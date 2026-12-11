"""Who sees which reviews on a proposal (ProtectedProposalListSerializer.reviews), as
upstream fixed it (#1202): staff and those who run the call's workflow see
all of them; a reviewer sees only their own; another role on the managing
organisation sees none; the applicant team sees submitted reviews once the
proposal is decided, if the call allows."""

from django.test import TestCase
from rest_framework.test import APIRequestFactory

from waldur_core.permissions.fixtures import CustomerRole, ProposalRole
from waldur_core.structure.tests import factories as structure_factories
from waldur_mastermind.proposal import models, serializers
from waldur_mastermind.proposal.tests import factories, fixtures


class ReviewsOnProposalTest(TestCase):
    def setUp(self):
        self.fixture = fixtures.ProposalFixture()
        self.proposal = self.fixture.proposal_submitted
        self.first = factories.ReviewFactory(
            proposal=self.proposal,
            reviewer=self.fixture.reviewer_1,
            state=models.Review.States.SUBMITTED,
        )
        self.second = factories.ReviewFactory(
            proposal=self.proposal,
            reviewer=self.fixture.reviewer_2,
            state=models.Review.States.SUBMITTED,
        )

    def all_reviews(self, **filters):
        return {
            review.uuid.hex for review in self.proposal.review_set.filter(**filters)
        }

    def reviews_seen_by(self, user):
        request = APIRequestFactory().get("/")
        request.user = user
        data = serializers.ProtectedProposalListSerializer(
            self.proposal, context={"request": request}
        ).data
        return {review["uuid"] for review in data["reviews"]}

    def test_staff_see_every_review(self):
        staff = structure_factories.UserFactory(is_staff=True)
        self.assertEqual(self.reviews_seen_by(staff), self.all_reviews())

    def test_a_call_manager_sees_every_review(self):
        self.assertEqual(
            self.reviews_seen_by(self.fixture.call_manager), self.all_reviews()
        )

    def test_a_reviewer_sees_only_their_own(self):
        seen = self.reviews_seen_by(self.fixture.reviewer_1)
        self.assertEqual(seen, self.all_reviews(reviewer=self.fixture.reviewer_1))
        self.assertNotIn(self.second.uuid.hex, seen)

    def test_another_role_on_the_managing_organisation_sees_none(self):
        user = structure_factories.UserFactory()
        self.proposal.round.call.manager.customer.add_user(user, CustomerRole.SUPPORT)
        self.assertEqual(self.reviews_seen_by(user), set())

    def test_a_call_manager_on_the_applicant_team_sees_only_what_applicants_do(self):
        manager = self.fixture.call_manager
        self.proposal.add_user(manager, ProposalRole.MEMBER)
        self.assertEqual(self.reviews_seen_by(manager), set())

    def test_the_applicant_team_once_decided_if_the_call_allows(self):
        member = structure_factories.UserFactory()
        self.proposal.add_user(member, ProposalRole.MEMBER)
        self.assertEqual(self.reviews_seen_by(member), set())
        call = self.proposal.round.call
        call.reviews_visible_to_submitters = True
        call.save()
        self.proposal.state = models.Proposal.States.ACCEPTED
        self.proposal.save()
        self.assertEqual(
            self.reviews_seen_by(member),
            self.all_reviews(state=models.Review.States.SUBMITTED),
        )
